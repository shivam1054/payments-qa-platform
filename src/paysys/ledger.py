"""Double-entry, append-only, hash-chained ledger.

Rules enforced here, at the only place postings are written:
- an entry's postings sum to zero, in one currency (INV-01), with at least two postings;
- every account exists and shares the entry's currency;
- the cached balance on each account moves in the same transaction as its postings (INV-03);
- customer accounts may not go below zero (INV-04), checked inside the write transaction;
- entries are never updated or deleted; a correction is a new entry with `corrects` set (INV-09);
- each entry carries hash(prev_hash + content), so any edit to history breaks the chain.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass

GENESIS = "0" * 64

# Account kinds. Customer accounts hold client money; the rest are the platform's books.
CUSTOMER = "customer"
IN_FLIGHT = "payouts_in_flight"  # reserved for payouts the bank has not settled yet
EXTERNAL_BANK = "external_bank"  # mirror of money held at / moved through the partner bank
FEE_REVENUE = "fee_revenue"
SUSPENSE = "suspense"  # money that arrived for no known account: parked, never lost
SYSTEM_KINDS = (IN_FLIGHT, EXTERNAL_BANK, FEE_REVENUE, SUSPENSE)


class LedgerError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Posting:
    account_id: str
    amount: int  # signed minor units: + credit to the account's balance, - debit


def _hash(prev: str, entry_id: str, kind: str, transfer_id: str | None, corrects: str | None,
          postings: list[Posting], currency: str) -> str:  # fmt: skip
    body = json.dumps([entry_id, kind, transfer_id, corrects, currency,
                       [[p.account_id, p.amount] for p in postings]], separators=(",", ":"))  # fmt: skip
    return hashlib.sha256((prev + body).encode()).hexdigest()


def post(c: sqlite3.Connection, *, entry_id: str, kind: str, postings: list[Posting],
         currency: str, now: str, transfer_id: str | None = None,
         corrects: str | None = None) -> None:  # fmt: skip
    """Write one balanced entry. Must be called inside Store.tx()."""
    if len(postings) < 2:
        raise LedgerError("unbalanced", "an entry needs at least two postings")
    for p in postings:
        if not isinstance(p.amount, int) or isinstance(p.amount, bool):
            raise LedgerError("not_integer", "posting amounts must be int minor units")
    if sum(p.amount for p in postings) != 0:
        raise LedgerError("unbalanced", "postings must sum to zero")
    for p in postings:
        row = c.execute("SELECT kind, currency, balance FROM accounts WHERE id = ?",
                        (p.account_id,)).fetchone()  # fmt: skip
        if row is None:
            raise LedgerError("unknown_account", f"account {p.account_id} does not exist")
        if row["currency"] != currency:
            raise LedgerError("currency_mismatch", "all postings must share the entry currency")
        if row["kind"] == CUSTOMER and row["balance"] + p.amount < 0:
            raise LedgerError("insufficient_funds", "the account balance is too low")
    last = c.execute("SELECT hash FROM entries ORDER BY seq DESC LIMIT 1").fetchone()
    prev = last["hash"] if last else GENESIS
    c.execute(
        "INSERT INTO entries (id, transfer_id, kind, corrects, created_at, prev_hash, hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (entry_id, transfer_id, kind, corrects, now, prev,
         _hash(prev, entry_id, kind, transfer_id, corrects, postings, currency)),
    )  # fmt: skip
    for p in postings:
        c.execute("INSERT INTO postings (entry_id, account_id, amount, currency) VALUES (?, ?, ?, ?)",
                  (entry_id, p.account_id, p.amount, currency))  # fmt: skip
        c.execute("UPDATE accounts SET balance = balance + ? WHERE id = ?", (p.amount, p.account_id))


def verify_chain(c: sqlite3.Connection) -> list[str]:
    """Recompute every hash; return the ids of entries whose hash no longer matches (INV-09)."""
    broken, prev = [], GENESIS
    for e in c.execute("SELECT * FROM entries ORDER BY seq").fetchall():
        rows = c.execute("SELECT account_id, amount, currency FROM postings WHERE entry_id = ? "
                         "ORDER BY rowid", (e["id"],)).fetchall()  # fmt: skip
        postings = [Posting(r["account_id"], r["amount"]) for r in rows]
        currency = rows[0]["currency"] if rows else ""
        want = _hash(prev, e["id"], e["kind"], e["transfer_id"], e["corrects"], postings, currency)
        if e["prev_hash"] != prev or e["hash"] != want:
            broken.append(e["id"])
        prev = e["hash"]
    return broken
