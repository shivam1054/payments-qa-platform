"""Reconciliation: compare the ledger with the bank's own record (INV-08).

Breaks are reported, never fixed automatically: a person investigates and books a correcting
entry (FM-16). This is the production monitor that catches anything the tests missed.
"""

from __future__ import annotations

from dataclasses import dataclass

from paysys import ledger
from paysys.bank import Bank
from paysys.store import Store


@dataclass(frozen=True)
class Break:
    kind: str  # missing_in_ledger | paid_but_not_settled | settled_but_not_paid | amount_mismatch
    #            | double_payout | external_balance | returned_not_booked
    reference: str
    ledger_minor: int | None
    bank_minor: int | None


def reconcile(store: Store, bank: Bank) -> list[Break]:
    c = store.read()
    breaks: list[Break] = []
    transfers = {r["id"]: r for r in c.execute("SELECT * FROM transfers WHERE kind = 'payout'")}
    for p in bank.payments.values():
        if p.times_paid > 1:
            breaks.append(Break("double_payout", p.payment_id, None, p.amount * p.times_paid))
        t = transfers.get(p.payment_id)
        if t is None:
            breaks.append(Break("missing_in_ledger", p.payment_id, None, p.amount))
            continue
        if t["amount"] != p.amount:
            breaks.append(Break("amount_mismatch", p.payment_id, t["amount"], p.amount))
        if p.status == "settled" and t["status"] != "settled":
            breaks.append(Break("paid_but_not_settled", p.payment_id, t["amount"], p.amount))
        if p.status == "returned" and t["status"] != "returned":
            breaks.append(Break("returned_not_booked", p.payment_id, t["amount"], p.amount))
    for tid, t in transfers.items():
        bp = bank.payments.get(tid)
        if t["status"] in ("settled", "returned") and (bp is None or bp.status not in
                                                       ("settled", "returned")):  # fmt: skip
            breaks.append(Break("settled_but_not_paid", tid, t["amount"], None))
    ext = c.execute("SELECT balance FROM accounts WHERE kind = ? AND tenant_id IS NULL",
                    (ledger.EXTERNAL_BANK,)).fetchone()["balance"]  # fmt: skip
    if -ext != bank.net_balance():
        breaks.append(Break("external_balance", "external_bank", -ext, bank.net_balance()))
    return breaks
