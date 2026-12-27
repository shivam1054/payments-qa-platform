"""Money mutants: real payment bugs, injected one at a time. The suite must catch every one.

A test suite that cannot fail protects nothing. Each mutant below is a bug that has cost real
payment companies money (or would). `scripts/mutants.py` copies the repo, applies one mutant,
runs the fast suite, and requires it to FAIL. A surviving mutant is a hole in the tests: add a
test that kills it, then a row in docs/lessons.md.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Mutant:
    id: str
    bug: str
    file: str
    old: str
    new: str


S = "src/paysys/service.py"
MUTANTS = [
    Mutant(
        "M01",
        "balance check ignores the fee: overdraft by the fee amount",
        S,
        'if src["balance"] < amount + fee:',
        'if src["balance"] < amount:',
    ),
    Mutant(
        "M02",
        "a bank timeout is treated as a rejection: funds released though the bank paid",
        S,
        "        except BankTimeout:\n            return False",
        '        except BankTimeout:\n            outcome = "rejected"',
    ),
    Mutant(
        "M03",
        "same idempotency key with a different body is replayed instead of refused",
        S,
        'if row["request_hash"] != request_hash:',
        "if False:",
    ),
    Mutant(
        "M04",
        "duplicate bank callbacks are applied again",
        S,
        'return {"result": "duplicate"}  # FM-13',
        "pass",
    ),
    Mutant(
        "M05",
        "the same deposit notified twice is credited twice",
        S,
        'return "duplicate"  # FM-15: the same deposit under a new callback id',
        "pass",
    ),
    Mutant(
        "M06",
        "a returned payout refunds the amount but keeps the fee",
        S,
        """                                  Posting(self.system[ledger.FEE_REVENUE], -t["fee"]),
                                  Posting(t["source_account"], t["amount"] + t["fee"])])""",
        """                                  Posting(t["source_account"], t["amount"])])""",
    ),
    Mutant(
        "M07",
        "fee rounds down instead of half up",
        "src/paysys/money.py",
        "variable = (amount * bps + 5_000) // 10_000",
        "variable = amount * bps // 10_000",
    ),
    Mutant(
        "M08",
        "client view applies older events delivered late (status goes backwards)",
        S,
        'elif event["version"] > row["version"]:',
        "else:",
    ),
    Mutant(
        "M09",
        "a state change is committed without its outbox event",
        S,
        """                  (status, failure, self.clock.iso(), t["id"]))  # fmt: skip
        self._emit(c, t["id"])""",
        """                  (status, failure, self.clock.iso(), t["id"]))  # fmt: skip""",
    ),
    Mutant(
        "M10",
        "the ledger backstop lets a customer account go negative",
        "src/paysys/ledger.py",
        'if row["kind"] == CUSTOMER and row["balance"] + p.amount < 0:',
        "if False:",
    ),
    Mutant(
        "M11",
        "cached balance drifts from the journal on debits",
        "src/paysys/ledger.py",
        "(p.amount, p.account_id))",
        "(p.amount if p.amount > 0 else p.amount + 1, p.account_id))",
    ),
    Mutant(
        "M12",
        "the hash chain does not cover amounts: history can be edited unnoticed",
        "src/paysys/ledger.py",
        "[[p.account_id, p.amount] for p in postings]",
        "[[p.account_id] for p in postings]",
    ),
    Mutant(
        "M13",
        "source account is not checked against the client: one client spends another's money",
        S,
        '"SELECT * FROM accounts WHERE id = ? AND tenant_id = ? AND kind = ?"',
        '"SELECT * FROM accounts WHERE id = ? AND (tenant_id = ? OR 1) AND kind = ?"',
    ),
    Mutant(
        "M14",
        "callback signature is not verified, only its presence",
        S,
        "if not signature or not hmac.compare_digest(want, signature):",
        "if not signature:",
    ),
    Mutant(
        "M15",
        "each retry to the bank uses a new payment id: the bank cannot deduplicate",
        S,
        'outcome = self.bank.submit(t["id"], t["amount"], t["destination"])',
        'outcome = self.bank.submit(t["id"] + self.ids.new("r"), t["amount"], t["destination"])',
    ),
    Mutant(
        "M16",
        "a rejected payout releases the amount but not the fee",
        S,
        """                    postings=[Posting(self.system[ledger.IN_FLIGHT], -(t["amount"] + t["fee"])),
                              Posting(t["source_account"], t["amount"] + t["fee"])])  # fmt: skip
        self._set_status(c, t, "failed", failure=reason)""",
        """                    postings=[Posting(self.system[ledger.IN_FLIGHT], -t["amount"]),
                              Posting(t["source_account"], t["amount"])])  # fmt: skip
        self._set_status(c, t, "failed", failure=reason)""",
    ),
    Mutant(
        "M17",
        "the payout consumer acks events it could not process (timeouts are lost)",
        "src/paysys/system.py",
        "if done and not self._roll(self.faults.consumer_crash):",
        "if not self._roll(self.faults.consumer_crash):",
    ),
    Mutant(
        "M18",
        "a settle callback is booked even if the bank's amount differs",
        S,
        'return "amount_mismatch"  # never post a bank figure',
        "pass  # never post a bank figure",
    ),
    Mutant(
        "M19",
        "money input accepts leading zeros and signs",
        "src/paysys/money.py",
        'MINOR_RE = re.compile(r"^(0|[1-9][0-9]{0,14})$")',
        'MINOR_RE = re.compile(r"^[+-]?[0-9]{1,16}$")',
    ),
    Mutant(
        "M20",
        "a payout is settled on the bank's word without checking its current state",
        S,
        """            if t["status"] not in ("pending", "submitted"):
                return "ignored"  # e.g. already settled""",
        """            if False:
                return "ignored"  # e.g. already settled""",
    ),
]
