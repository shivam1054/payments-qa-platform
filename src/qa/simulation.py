"""Deterministic simulation testing (idea from TigerBeetle's simulator and FoundationDB).

One seed decides everything: the fault probabilities, every operation, every amount, every
retry, crash and duplicate. The world is driven step by step (no threads, a controllable
clock), so a failing seed replays exactly: `pytest tests/simulation --seed <n>`.

Each run:
1. builds a system with a random fault profile (bank timeouts before/after receipt, rejects,
   returns, duplicate callbacks, duplicate publishes, out-of-order delivery, relay and consumer
   crashes, process restarts);
2. applies a random sequence of client operations, including retries with the same key,
   key reuse with a different body, overdrawing payouts and duplicate deposits;
3. checks every invariant after every operation and every world step, plus two properties
   the oracle cannot see on its own: replays return the original result, and client views
   never move backwards;
4. lets the system go idle and checks the at-rest invariants (reconciliation with the bank,
   no stuck funds, views caught up).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from paysys.bank import BankFaults
from paysys.broker import BrokerFaults
from paysys.system import Faults, PaymentSystem
from qa.invariants import Violation, check_all


@dataclass
class SimResult:
    seed: int
    operations: int
    violations: list[Violation] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.violations

    def report(self) -> str:
        tail = "\n    ".join(self.trace[-25:])
        return (f"seed {self.seed}: {len(self.violations)} violation(s) after {self.operations} ops\n  "
                + "\n  ".join(map(str, self.violations[:10]))
                + f"\n  last operations:\n    {tail}\n"
                f"  replay: uv run pytest tests/simulation --seed {self.seed} -p no:randomly")  # fmt: skip


def fault_profile(rng: random.Random, intensity: float = 1.0) -> Faults:
    r = lambda hi: round(rng.uniform(0, hi * intensity), 3)  # noqa: E731
    return Faults(
        bank=BankFaults(
            timeout_before=r(0.3),
            timeout_after=r(0.3),
            reject=r(0.2),
            return_after_settle=r(0.1),
            duplicate_callback=r(0.3),
            settle_ticks=rng.randint(1, 4),
        ),  # fmt: skip
        broker=BrokerFaults(duplicate_publish=r(0.3), reorder=r(0.5)),
        relay_crash_before_mark=r(0.2),
        consumer_crash=r(0.2),
        lose_callback_response=r(0.2),
    )


def run(seed: int, *, operations: int = 120, intensity: float = 1.0,
        check_every_step: bool = True) -> SimResult:  # fmt: skip
    rng = random.Random(seed)
    system = PaymentSystem(seed=seed, faults=fault_profile(rng, intensity))
    res = SimResult(seed, operations)
    svc = system.service
    tenants = [svc.create_tenant() for _ in range(2)]
    accounts = {t.id: [svc.open_account(t.id)["id"] for _ in range(3)] for t in tenants}
    sent: list[tuple[str, str, dict, tuple[int, dict]]] = []  # tenant, key, body, first result
    view_versions: dict[str, int] = {}
    deposit_refs: list[str] = []
    stats = {"deposits": 0, "internal": 0, "payouts": 0, "retries": 0, "key_reuse": 0,
             "restarts": 0, "steps": 0, "refused": 0}  # fmt: skip

    def check(where: str) -> None:
        if not check_every_step:
            return
        for viol in check_all(system):
            res.violations.append(Violation(viol.invariant, f"{viol.detail} (after {where})"))
        for r in system.store.read().execute("SELECT transfer_id, version FROM views"):
            if r["version"] < view_versions.get(r["transfer_id"], 0):
                res.violations.append(Violation("INV-12", f"view of {r['transfer_id']} went back "
                                                          f"to v{r['version']} (after {where})"))  # fmt: skip
            view_versions[r["transfer_id"]] = r["version"]

    for i in range(operations):
        if res.violations:
            break
        op = rng.choices(["deposit", "internal", "payout", "retry", "reuse", "step", "restart"],
                         weights=[3, 3, 5, 3, 1, 6, 0.3])[0]  # fmt: skip
        t = rng.choice(tenants)
        accts = accounts[t.id]
        try:
            if op == "deposit":
                if deposit_refs and rng.random() < 0.2:
                    ref = rng.choice(deposit_refs)  # the bank notifies the same deposit again
                else:
                    ref = f"dep_{seed}_{i}"
                    deposit_refs.append(ref)
                target = rng.choice(accts) if rng.random() < 0.95 else "acct_unknown"
                system.bank.receive_deposit(ref, target, rng.choice([500, 10_000, 250_000]))
                stats["deposits"] += 1
                res.trace.append(f"{i} deposit {ref} -> {target}")
            elif op in ("internal", "payout"):
                body = {"kind": op, "source_account_id": rng.choice(accts),
                        "amount_minor": str(rng.choice([1, 99, 1_000, 25_000, 400_000]))}  # fmt: skip
                if op == "internal":
                    body["destination_account_id"] = rng.choice([a for a in accts
                                                                 if a != body["source_account_id"]])  # fmt: skip
                else:
                    body["destination_iban"] = "DE89370400440532013000"
                key = f"k_{seed}_{i}"
                result = svc.create_transfer(t.id, key, body)
                sent.append((t.id, key, body, result))
                stats[op if op == "internal" else "payouts"] += 1
                stats["refused"] += result[0] >= 400
                res.trace.append(f"{i} {op} {body['amount_minor']} key={key} -> {result[0]}")
            elif op == "retry" and sent:
                tid, key, body, first = rng.choice(sent)
                again = svc.create_transfer(tid, key, body)
                stats["retries"] += 1
                strip = lambda r: {k: v for k, v in r.items() if k != "replayed"}  # noqa: E731
                if again[0] != first[0] or strip(again[1]) != strip(first[1]):
                    res.violations.append(Violation("INV-06", f"retry of {key} returned {again[0]} "
                                                              f"!= original {first[0]}"))  # fmt: skip
                res.trace.append(f"{i} retry key={key} -> {again[0]}")
            elif op == "reuse" and sent:
                tid, key, body, _ = rng.choice(sent)
                changed = {**body, "amount_minor": str(int(body["amount_minor"]) + 1)}
                try:
                    svc.create_transfer(tid, key, changed)
                    res.violations.append(Violation("INV-06", f"key {key} accepted a different body"))
                except Exception as e:  # noqa: BLE001
                    if getattr(e, "code", "") != "idempotency_key_reused":
                        raise
                stats["key_reuse"] += 1
                res.trace.append(f"{i} reuse key={key} with a different body")
            elif op == "step":
                for _ in range(rng.randint(1, 3)):
                    system.step()
                    stats["steps"] += 1
                res.trace.append(f"{i} step")
            elif op == "restart":
                system.restart()
                stats["restarts"] += 1
                res.trace.append(f"{i} process restart")
        except Exception as e:  # noqa: BLE001
            if getattr(e, "status", 500) >= 500 or not hasattr(e, "status"):
                res.violations.append(Violation("CRASH", f"{type(e).__name__}: {e} during {op}"))
                break
        check(f"op {i} {op}")

    if not res.violations:
        try:
            system.faults.bank.timeout_before = system.faults.bank.timeout_after = 0
            system.faults.consumer_crash = system.faults.relay_crash_before_mark = 0
            system.faults.bank.return_after_settle = 0
            system.run_until_idle(max_steps=400)
            res.violations += check_all(system, at_rest=True)
        except RuntimeError as e:
            res.violations.append(Violation("LIVENESS", str(e)))
    res.stats = stats
    return res
