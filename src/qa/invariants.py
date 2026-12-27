"""The money oracle: every invariant in docs/invariants.md as an executable check.

`check_all(system)` returns the violations (empty = healthy). Call it after every step that
moves money. `at_rest=True` adds the checks that only hold once the system is idle (bank
callbacks delivered, outbox drained): reconciliation, no stuck funds, views caught up.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass

from paysys import ledger
from paysys.money import fee_for
from paysys.service import PAYOUT_FEE, TRANSITIONS
from paysys.system import PaymentSystem


@dataclass(frozen=True)
class Violation:
    invariant: str
    detail: str

    def __str__(self) -> str:
        return f"{self.invariant}: {self.detail}"


class InvariantError(AssertionError):
    pass


def check_all(system: PaymentSystem, *, at_rest: bool = False) -> list[Violation]:
    c = system.store.read()
    v: list[Violation] = []
    add = lambda inv, msg: v.append(Violation(inv, msg))  # noqa: E731

    accounts = {r["id"]: r for r in c.execute("SELECT * FROM accounts")}
    postings = c.execute("SELECT * FROM postings").fetchall()
    entries = {r["id"]: r for r in c.execute("SELECT * FROM entries")}
    transfers = {r["id"]: r for r in c.execute("SELECT * FROM transfers")}
    by_entry: dict[str, list] = defaultdict(list)
    for p in postings:
        by_entry[p["entry_id"]].append(p)

    # INV-01 every entry balances in one currency
    for eid in entries:
        ps = by_entry.get(eid, [])
        if len(ps) < 2 or sum(p["amount"] for p in ps) != 0:
            add("INV-01", f"entry {eid} does not balance: {[p['amount'] for p in ps]}")
        if len({p["currency"] for p in ps}) > 1:
            add("INV-01", f"entry {eid} mixes currencies")
    # INV-02 conservation
    total = sum(a["balance"] for a in accounts.values())
    if total != 0:
        add("INV-02", f"sum of all balances is {total}, not 0")
    # INV-03 cached balance == recomputed
    recomputed = Counter()
    for p in postings:
        recomputed[p["account_id"]] += p["amount"]
    for aid, a in accounts.items():
        if a["balance"] != recomputed[aid]:
            add("INV-03", f"{aid} cached {a['balance']} != journal {recomputed[aid]}")
    # INV-04 no overdraft
    for aid, a in accounts.items():
        if a["kind"] == ledger.CUSTOMER and a["balance"] < 0:
            add("INV-04", f"{aid} balance {a['balance']} < 0")
    # INV-05 integers only
    for table, cols in (("postings", ("amount",)), ("accounts", ("balance",)),
                        ("transfers", ("amount", "fee"))):  # fmt: skip
        for col in cols:
            bad = c.execute(f"SELECT COUNT(*) FROM {table} WHERE typeof({col}) != 'integer'").fetchone()[0]
            if bad:
                add("INV-05", f"{bad} non-integer values in {table}.{col}")
    # INV-06 one transfer per idempotency key, one key per API transfer
    keyed = Counter()
    for r in c.execute("SELECT response FROM idempotency"):
        resp = json.loads(r["response"])
        tid = resp.get("id") or (resp.get("transfer") or {}).get("id")
        if tid:
            keyed[tid] += 1
    for tid, t in transfers.items():
        if t["kind"] in ("internal", "payout") and keyed[tid] != 1:
            add("INV-06", f"transfer {tid} is referenced by {keyed[tid]} idempotency records")
    # INV-07 no double payout at the bank
    for p in system.bank.payments.values():
        if p.times_paid > 1:
            add("INV-07", f"bank paid {p.payment_id} {p.times_paid} times")
        if p.payment_id not in transfers:
            add("INV-07", f"bank paid unknown payment {p.payment_id}")
    # INV-09 append-only, hash chain, corrections linked to the same transfer
    for eid in ledger.verify_chain(c):
        add("INV-09", f"entry {eid} fails the hash chain (history was changed)")
    for eid, e in entries.items():
        if e["corrects"] and (e["corrects"] not in entries
                              or entries[e["corrects"]]["transfer_id"] != e["transfer_id"]):  # fmt: skip
            add("INV-09", f"correction {eid} does not point to an entry of the same transfer")
    # INV-10 entries match transfer state; INV-15 fees exact
    kinds_by_transfer: dict[str, Counter] = defaultdict(Counter)
    for e in entries.values():
        if e["transfer_id"]:
            kinds_by_transfer[e["transfer_id"]][e["kind"]] += 1
    expect = {
        ("internal", "settled"): {"internal": 1},
        ("deposit", "settled"): {"deposit": 1},
        ("payout", "pending"): {"payout_reserve": 1},
        ("payout", "submitted"): {"payout_reserve": 1},
        ("payout", "settled"): {"payout_reserve": 1, "payout_settle": 1},
        ("payout", "failed"): {"payout_reserve": 1, "payout_release": 1},
        ("payout", "returned"): {"payout_reserve": 1, "payout_settle": 1, "payout_return": 1},
    }
    for tid, t in transfers.items():
        got = dict(kinds_by_transfer.get(tid, {}))
        want = expect.get((t["kind"], t["status"]))
        if t["status"] == "failed" and t["failure"] == "insufficient_funds":
            want = {}
        if want is None:
            add("INV-12", f"transfer {tid} has illegal kind/status {t['kind']}/{t['status']}")
        elif got != want:
            add("INV-10", f"transfer {tid} ({t['kind']}/{t['status']}) has entries {got}, want {want}")
        if t["kind"] == "payout" and t["fee"] != fee_for(t["amount"], **PAYOUT_FEE):
            add("INV-15", f"payout {tid} fee {t['fee']} != formula {fee_for(t['amount'], **PAYOUT_FEE)}")
        for e in entries.values():
            if e["transfer_id"] != tid:
                continue
            moved = sum(abs(p["amount"]) for p in by_entry[e["id"]]) // 2
            want_moved = t["amount"] + (t["fee"] if e["kind"].startswith("payout") else 0)
            if moved != want_moved:
                add("INV-10", f"entry {e['id']} ({e['kind']}) moves {moved}, want {want_moved}")
    fee_rev = accounts[system.service.system[ledger.FEE_REVENUE]]["balance"]
    fees_kept = sum(t["fee"] for t in transfers.values() if t["kind"] == "payout"
                    and t["status"] == "settled")  # fmt: skip
    if fee_rev != fees_kept:
        add("INV-15", f"fee revenue {fee_rev} != fees of settled payouts {fees_kept}")
    # INV-12 legal statuses; views never ahead of the source of truth
    for tid, t in transfers.items():
        if t["status"] not in TRANSITIONS:
            add("INV-12", f"transfer {tid} has unknown status {t['status']}")
    for r in c.execute("SELECT * FROM views"):
        t = transfers.get(r["transfer_id"])
        if t is None or r["version"] > t["version"]:
            add("INV-12", f"view of {r['transfer_id']} is ahead of the transfer")
    # INV-13 one outbox event per transfer version
    events = Counter()
    for r in c.execute("SELECT payload FROM outbox"):
        p = json.loads(r["payload"])
        events[(p["transfer_id"], p["version"])] += 1
    for tid, t in transfers.items():
        for ver in range(1, t["version"] + 1):
            if events[(tid, ver)] != 1:
                add("INV-13", f"transfer {tid} version {ver} has {events[(tid, ver)]} outbox events")
    # INV-14 tenant isolation in the data
    for tid, t in transfers.items():
        if t["kind"] in ("internal", "payout"):
            src = accounts.get(t["source_account"])
            if src is None or src["tenant_id"] != t["tenant_id"]:
                add("INV-14", f"transfer {tid} moves money from another tenant's account")
            if t["kind"] == "internal":
                dst = accounts.get(t["destination"])
                if dst is None or dst["tenant_id"] != t["tenant_id"]:
                    add("INV-14", f"transfer {tid} pays another tenant's account")

    if at_rest:
        # INV-08 ledger == bank
        for b in system.reconcile():
            add("INV-08", f"{b.kind} {b.reference}: ledger {b.ledger_minor} bank {b.bank_minor}")
        # INV-11 no stuck funds
        in_flight = accounts[system.service.system[ledger.IN_FLIGHT]]["balance"]
        reserved = sum(t["amount"] + t["fee"] for t in transfers.values()
                       if t["kind"] == "payout" and t["status"] in ("pending", "submitted"))  # fmt: skip
        if in_flight != reserved:
            add("INV-11", f"in-flight holds {in_flight}, open payouts reserve {reserved}")
        # At rest nothing may wait: a payout still open with no event in flight and no bank
        # payment in progress is stuck, and its reserve is customer money nobody can use.
        for t in transfers.values():
            if t["kind"] == "payout" and t["status"] in ("pending", "submitted"):
                bank = system.bank.payments.get(t["id"])
                if bank is None or bank.status not in ("accepted",):
                    add("INV-11", f"payout {t['id']} is stuck in {t['status']} at rest "
                                  f"(bank: {bank.status if bank else 'never received'})")  # fmt: skip
        # INV-12/13 views caught up, outbox drained
        for r in c.execute("SELECT * FROM views"):
            t = transfers[r["transfer_id"]]
            if (r["status"], r["version"]) != (t["status"], t["version"]):
                add("INV-12", f"view of {t['id']} is {r['status']} v{r['version']}, "
                              f"truth {t['status']} v{t['version']}")  # fmt: skip
        if system.relay.pending():
            add("INV-13", f"{system.relay.pending()} outbox events never published")
    return v


def assert_healthy(system: PaymentSystem, *, at_rest: bool = False) -> None:
    v = check_all(system, at_rest=at_rest)
    if v:
        raise InvariantError("money invariants broken:\n  " + "\n  ".join(map(str, v)))
