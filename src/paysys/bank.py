"""A simulated partner bank with real failure behaviour.

The bank is the external truth: it records what it actually paid. Tests and reconciliation
compare the ledger with this record, never the ledger with itself (INV-07, INV-08).

Behaviour (all faults are probabilities, driven by a seeded RNG so runs replay exactly):
- `submit(payment_id, ...)` is idempotent on payment_id: a repeat returns the stored outcome
  and never pays twice;
- timeout before receipt (FM-09): nothing recorded, raises BankTimeout;
- timeout after receipt (FM-10): payment recorded and accepted, but raises BankTimeout;
- reject (FM-11): recorded as rejected;
- accepted payments settle after a delay (`tick`), and may be returned later (FM-12);
- every state change produces a signed callback; callbacks may be sent twice (FM-13);
- incoming deposits produce signed callbacks, possibly twice (FM-15).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import random
from dataclasses import dataclass, field


class BankTimeout(Exception):
    """The call's outcome is unknown. Never treat it as a failure: the bank may have paid."""


@dataclass
class BankFaults:
    timeout_before: float = 0.0
    timeout_after: float = 0.0
    reject: float = 0.0
    return_after_settle: float = 0.0
    duplicate_callback: float = 0.0
    settle_ticks: int = 2  # ticks from acceptance to settlement


@dataclass
class BankPayment:
    payment_id: str
    amount: int
    destination: str
    status: str  # accepted | rejected | settled | returned
    ticks: int = 0
    times_paid: int = 0  # money actually sent out; must never exceed 1 (INV-07)
    return_code: str | None = None


@dataclass
class Bank:
    secret: bytes
    rng: random.Random = field(default_factory=lambda: random.Random(0))
    faults: BankFaults = field(default_factory=BankFaults)
    payments: dict[str, BankPayment] = field(default_factory=dict)
    deposits: dict[str, dict] = field(default_factory=dict)
    outbox: list[tuple[bytes, str]] = field(default_factory=list)  # (body, signature)
    _n: int = 0

    # -- calls from the platform ------------------------------------------------------------------

    def submit(self, payment_id: str, amount: int, destination: str) -> str:
        if not isinstance(amount, int) or amount <= 0:
            raise ValueError("bank only accepts positive integer cents")
        known = self.payments.get(payment_id)
        if known is not None:  # idempotent: a retry gets the stored outcome
            return "rejected" if known.status == "rejected" else "accepted"
        if self._roll(self.faults.timeout_before):
            raise BankTimeout("timed out before the bank received the request")
        status = "rejected" if self._roll(self.faults.reject) else "accepted"
        self.payments[payment_id] = BankPayment(payment_id, amount, destination, status)
        if self._roll(self.faults.timeout_after):
            raise BankTimeout("timed out after the bank received the request")
        return status

    def status(self, payment_id: str) -> str | None:
        p = self.payments.get(payment_id)
        return p.status if p else None

    # -- the bank's own progress ----------------------------------------------------------------

    def receive_deposit(self, bank_ref: str, account_ref: str, amount: int) -> None:
        """Money arrives from outside for one of the platform's accounts."""
        if bank_ref in self.deposits:
            return
        self.deposits[bank_ref] = {"amount": amount, "account_ref": account_ref}
        self._callback({"type": "deposit.received", "bank_ref": bank_ref,
                        "account_ref": account_ref, "amount_minor": str(amount)})  # fmt: skip

    def tick(self) -> None:
        for p in list(self.payments.values()):
            if p.status == "accepted":
                p.ticks += 1
                if p.ticks >= self.faults.settle_ticks:
                    p.status, p.times_paid = "settled", p.times_paid + 1
                    self._callback({"type": "payment.settled", "payment_id": p.payment_id,
                                    "amount_minor": str(p.amount)})  # fmt: skip
            elif (
                p.status == "settled"
                and p.return_code is None
                and self._roll(self.faults.return_after_settle)
            ):
                p.status, p.return_code = "returned", "R01"
                self._callback({"type": "payment.returned", "payment_id": p.payment_id,
                                "amount_minor": str(p.amount), "return_code": "R01"})  # fmt: skip
        for pid, p in self.payments.items():  # rejected payments notify once
            if p.status == "rejected" and p.ticks == 0:
                p.ticks = 1
                self._callback({"type": "payment.rejected", "payment_id": pid,
                                "amount_minor": str(p.amount)})  # fmt: skip

    def pop_callbacks(self) -> list[tuple[bytes, str]]:
        out, self.outbox = self.outbox, []
        return out

    # -- external truth for reconciliation ----------------------------------------------------

    def net_balance(self) -> int:
        """Money the platform holds at the bank: deposits in, minus payouts that left and were
        not returned."""
        paid = sum(p.amount for p in self.payments.values() if p.status == "settled")
        return sum(d["amount"] for d in self.deposits.values()) - paid

    def statement(self) -> list[dict]:
        return [{"payment_id": p.payment_id, "amount": p.amount, "status": p.status,
                 "times_paid": p.times_paid} for p in self.payments.values()]  # fmt: skip

    # -- helpers ----------------------------------------------------------------------------

    def sign(self, body: bytes) -> str:
        return hmac.new(self.secret, body, hashlib.sha256).hexdigest()

    def _callback(self, payload: dict) -> None:
        self._n += 1
        payload = {"callback_id": f"cb_{self._n:08d}", **payload}
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.outbox.append((body, self.sign(body)))
        if self._roll(self.faults.duplicate_callback):
            self.outbox.append((body, self.sign(body)))

    def _roll(self, p: float) -> bool:
        return bool(p) and self.rng.random() < p
