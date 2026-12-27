"""The payment service: accounts, transfers, payouts, bank callbacks.

Design rules that protect money (each tied to an invariant or failure mode):
- A request with an Idempotency-Key is processed once; the response is stored in the same
  transaction as its effects, so a retry replays it and a different body is refused (INV-06).
- A state change, its ledger entry and its outbox event are written in one transaction (INV-13).
- A payout reserves amount + fee before anything is sent (INV-04, INV-11).
- The bank is never called inside a database transaction.
- A bank timeout is never treated as a failure: the payment is retried with the same payment
  id, and only the bank's answer or callback decides the outcome (FM-09, FM-10).
- Corrections are new entries linked to the original, never edits (INV-09).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from dataclasses import dataclass

from paysys import ledger
from paysys.bank import Bank, BankTimeout
from paysys.broker import Broker
from paysys.clock import Clock, Ids
from paysys.ledger import Posting
from paysys.money import MoneyError, fee_for, fmt_minor, parse_minor
from paysys.store import Store

CURRENCY = "USD"
PAYOUT_FEE = {"flat": 25, "bps": 10, "maximum": 2_500}  # 0.25 USD + 0.10 %, at most 25.00 USD
TOPIC = "transfers"

# Legal transfer status moves (INV-12). Terminal: settled (internal/deposit), failed, returned.
TRANSITIONS: dict[str, set[str]] = {
    "pending": {"submitted", "settled", "failed"},
    "submitted": {"settled", "failed"},
    "settled": {"returned"},
    "failed": set(),
    "returned": set(),
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


@dataclass
class Tenant:
    id: str
    api_key: str


class PaymentService:
    def __init__(self, store: Store, bank: Bank, broker: Broker, clock: Clock, ids: Ids,
                 callback_secret: bytes):  # fmt: skip
        self.store, self.bank, self.broker, self.clock, self.ids = store, bank, broker, clock, ids
        self.callback_secret = callback_secret
        self.system: dict[str, str] = {}
        with store.tx() as c:
            for kind in ledger.SYSTEM_KINDS:
                row = c.execute("SELECT id FROM accounts WHERE kind = ? AND tenant_id IS NULL",
                                (kind,)).fetchone()  # fmt: skip
                if row is None:
                    aid = f"sys_{kind}"
                    c.execute("INSERT INTO accounts VALUES (?, NULL, ?, ?, 'active', 0, ?)",
                              (aid, kind, CURRENCY, clock.iso()))  # fmt: skip
                    self.system[kind] = aid
                else:
                    self.system[kind] = row["id"]

    # -- tenants and accounts -------------------------------------------------------------------

    def create_tenant(self) -> Tenant:
        t = Tenant(self.ids.new("ten"), "key_" + self.ids.new("k"))
        with self.store.tx() as c:
            c.execute("INSERT INTO tenants VALUES (?, ?)", (t.id, t.api_key))
        return t

    def tenant_for_key(self, api_key: str | None) -> str:
        row = self.store.read().execute("SELECT id FROM tenants WHERE api_key = ?",
                                        (api_key or "",)).fetchone()  # fmt: skip
        if row is None:
            raise ApiError(401, "unauthorized", "missing or invalid API key")
        return row["id"]

    def open_account(self, tenant_id: str, currency: str = CURRENCY) -> dict:
        if currency != CURRENCY:
            raise ApiError(422, "validation", "only USD accounts are supported")
        aid = self.ids.new("acct")
        with self.store.tx() as c:
            c.execute("INSERT INTO accounts VALUES (?, ?, ?, ?, 'active', 0, ?)",
                      (aid, tenant_id, ledger.CUSTOMER, currency, self.clock.iso()))  # fmt: skip
        return self.get_account(tenant_id, aid)

    def get_account(self, tenant_id: str, account_id: str) -> dict:
        row = (
            self.store.read()
            .execute("SELECT * FROM accounts WHERE id = ? AND tenant_id = ?", (account_id, tenant_id))
            .fetchone()
        )
        if row is None:  # another tenant's account is "not found", never "forbidden" (FM-18)
            raise ApiError(404, "not_found", "account not found")
        return {"id": row["id"], "currency": row["currency"], "status": row["status"],
                "balance_minor": fmt_minor(row["balance"])}  # fmt: skip

    def account_entries(self, tenant_id: str, account_id: str) -> list[dict]:
        self.get_account(tenant_id, account_id)
        rows = (
            self.store.read()
            .execute(
                "SELECT e.id, e.kind, e.transfer_id, e.corrects, e.created_at, p.amount FROM postings p "
                "JOIN entries e ON e.id = p.entry_id WHERE p.account_id = ? ORDER BY e.seq",
                (account_id,),
            )
            .fetchall()
        )
        return [{"entry_id": r["id"], "kind": r["kind"], "transfer_id": r["transfer_id"],
                 "corrects": r["corrects"], "amount_minor": str(r["amount"]),
                 "created_at": r["created_at"]} for r in rows]  # fmt: skip

    # -- transfers --------------------------------------------------------------------------

    def create_transfer(self, tenant_id: str, idem_key: str | None, body: dict) -> tuple[int, dict]:
        """POST /v1/transfers. Internal transfers settle at once (201). Payouts are accepted
        (202) with funds reserved; the bank leg runs asynchronously."""
        if not idem_key or not (1 <= len(idem_key) <= 255) or not idem_key.isascii():
            raise ApiError(422, "validation", "Idempotency-Key header is required (1-255 ASCII)")
        request_hash = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        with self.store.tx() as c:
            row = c.execute("SELECT * FROM idempotency WHERE tenant_id = ? AND key = ?",
                            (tenant_id, idem_key)).fetchone()  # fmt: skip
            if row is not None:
                if row["request_hash"] != request_hash:
                    raise ApiError(422, "idempotency_key_reused",
                                   "this Idempotency-Key was used with a different body")  # fmt: skip
                return row["status_code"], {**json.loads(row["response"]), "replayed": True}
            status_code, response = self._create(c, tenant_id, body)
            c.execute("INSERT INTO idempotency VALUES (?, ?, ?, 'completed', ?, ?)",
                      (tenant_id, idem_key, request_hash, status_code, json.dumps(response)))  # fmt: skip
        return status_code, response

    def _create(self, c: sqlite3.Connection, tenant_id: str, body: dict) -> tuple[int, dict]:
        kind = body.get("kind")
        if kind not in ("internal", "payout"):
            raise ApiError(422, "validation", "kind must be internal or payout")
        try:
            amount = parse_minor(body.get("amount_minor"))
        except MoneyError as e:
            raise ApiError(422, "validation", str(e)) from e
        src = self._own_account(c, tenant_id, body.get("source_account_id"))
        if kind == "internal":
            dst = self._own_account(c, tenant_id, body.get("destination_account_id"))
            if dst["id"] == src["id"]:
                raise ApiError(422, "validation", "source and destination must differ")
            destination, fee = dst["id"], 0
        else:
            destination = body.get("destination_iban") or ""
            if not (5 <= len(destination) <= 34) or not destination.isalnum():
                raise ApiError(422, "validation", "destination_iban must be 5-34 letters/digits")
            fee = fee_for(amount, **PAYOUT_FEE)
        tid, now = self.ids.new("xfer"), self.clock.iso()
        if src["balance"] < amount + fee:  # checked inside the write lock: no race (FM-04)
            self._insert_transfer(c, tid, tenant_id, kind, "failed", src["id"], destination,
                                  amount, fee, now, failure="insufficient_funds")  # fmt: skip
            self._emit(c, tid)
            return 422, {"type": "about:blank", "status": 422, "code": "insufficient_funds",
                         "detail": "available balance is below amount + fee",
                         "transfer": self._transfer_view(c, tid)}  # fmt: skip
        if kind == "internal":
            self._insert_transfer(c, tid, tenant_id, kind, "settled", src["id"], destination,
                                  amount, 0, now)  # fmt: skip
            ledger.post(c, entry_id=self.ids.new("ent"), kind="internal", transfer_id=tid,
                        currency=CURRENCY, now=now,
                        postings=[Posting(src["id"], -amount), Posting(destination, amount)])  # fmt: skip
            self._emit(c, tid)
            return 201, self._transfer_view(c, tid)
        self._insert_transfer(c, tid, tenant_id, kind, "pending", src["id"], destination,
                              amount, fee, now)  # fmt: skip
        ledger.post(c, entry_id=self.ids.new("ent"), kind="payout_reserve", transfer_id=tid,
                    currency=CURRENCY, now=now,
                    postings=[Posting(src["id"], -(amount + fee)),
                              Posting(self.system[ledger.IN_FLIGHT], amount + fee)])  # fmt: skip
        self._emit(c, tid)
        return 202, self._transfer_view(c, tid)

    def get_transfer(self, tenant_id: str, transfer_id: str) -> dict:
        c = self.store.read()
        row = c.execute("SELECT id FROM transfers WHERE id = ? AND tenant_id = ?",
                        (transfer_id, tenant_id)).fetchone()  # fmt: skip
        if row is None:
            raise ApiError(404, "not_found", "transfer not found")
        return self._transfer_view(c, transfer_id)

    def client_view(self, tenant_id: str, transfer_id: str) -> dict:
        """The eventually consistent status a client dashboard shows (built from events)."""
        self.get_transfer(tenant_id, transfer_id)
        row = self.store.read().execute("SELECT * FROM views WHERE transfer_id = ?",
                                        (transfer_id,)).fetchone()  # fmt: skip
        return {"transfer_id": transfer_id, "status": row["status"] if row else None,
                "version": row["version"] if row else 0}  # fmt: skip

    # -- payout processing (consumer of transfer events) ------------------------------------------

    def process_payout_event(self, event: dict) -> bool:
        """Submit a pending payout to the bank. Returns True when the event may be acked.
        A timeout returns False: the event is redelivered and retried with the same payment id."""
        consumer, eid = "payout_processor", event["event_id"]
        with self.store.tx() as c:
            if c.execute("SELECT 1 FROM inbox WHERE consumer = ? AND event_id = ?",
                         (consumer, eid)).fetchone():  # fmt: skip
                return True  # already applied (FM-06)
            t = self._transfer(c, event["transfer_id"])
            if t["kind"] != "payout" or t["status"] != "pending":
                c.execute("INSERT INTO inbox VALUES (?, ?)", (consumer, eid))
                return True
        try:
            outcome = self.bank.submit(t["id"], t["amount"], t["destination"])  # outside any tx
        except BankTimeout:
            return False  # unknown outcome: never release funds here (FM-09, FM-10)
        with self.store.tx() as c:
            t = self._transfer(c, t["id"])
            if t["status"] == "pending":
                if outcome == "accepted":
                    self._move(c, t, "submitted")
                else:
                    self._release(c, t, "bank_rejected")
            c.execute("INSERT OR IGNORE INTO inbox VALUES (?, ?)", (consumer, eid))
        return True

    def project_view(self, event: dict) -> None:
        """Client-facing view: applies an event only if it is newer than what it has, so
        out-of-order or duplicate delivery never moves a status backwards (FM-07, INV-12)."""
        with self.store.tx() as c:
            row = c.execute("SELECT version FROM views WHERE transfer_id = ?",
                            (event["transfer_id"],)).fetchone()  # fmt: skip
            if row is None:
                c.execute("INSERT INTO views VALUES (?, ?, ?)",
                          (event["transfer_id"], event["status"], event["version"]))  # fmt: skip
            elif event["version"] > row["version"]:
                c.execute("UPDATE views SET status = ?, version = ? WHERE transfer_id = ?",
                          (event["status"], event["version"], event["transfer_id"]))  # fmt: skip

    # -- bank callbacks ---------------------------------------------------------------------

    def handle_bank_callback(self, body: bytes, signature: str | None) -> dict:
        want = hmac.new(self.callback_secret, body, hashlib.sha256).hexdigest()
        if not signature or not hmac.compare_digest(want, signature):
            raise ApiError(401, "bad_signature", "callback signature does not verify")  # FM-14
        try:
            cb = json.loads(body)
            cb_id, kind = cb["callback_id"], cb["type"]
        except (ValueError, KeyError, TypeError) as e:
            raise ApiError(422, "validation", "malformed callback") from e
        with self.store.tx() as c:
            if c.execute("SELECT 1 FROM inbox WHERE consumer = 'bank' AND event_id = ?",
                         (cb_id,)).fetchone():  # fmt: skip
                return {"result": "duplicate"}  # FM-13
            result = self._apply_callback(c, kind, cb)
            c.execute("INSERT INTO inbox VALUES ('bank', ?)", (cb_id,))
        return {"result": result}

    def _apply_callback(self, c: sqlite3.Connection, kind: str, cb: dict) -> str:
        now = self.clock.iso()
        if kind == "deposit.received":
            if c.execute("SELECT 1 FROM deposits WHERE bank_ref = ?", (cb["bank_ref"],)).fetchone():
                return "duplicate"  # FM-15: the same deposit under a new callback id
            amount = parse_minor(cb["amount_minor"])
            acct = c.execute("SELECT id, tenant_id FROM accounts WHERE id = ? AND kind = ?",
                             (cb["account_ref"], ledger.CUSTOMER)).fetchone()  # fmt: skip
            target = acct["id"] if acct else self.system[ledger.SUSPENSE]
            tid = self.ids.new("xfer")
            self._insert_transfer(c, tid, acct["tenant_id"] if acct else "", "deposit", "settled",
                                  self.system[ledger.EXTERNAL_BANK], target, amount, 0, now)  # fmt: skip
            ledger.post(c, entry_id=self.ids.new("ent"), kind="deposit", transfer_id=tid,
                        currency=CURRENCY, now=now,
                        postings=[Posting(self.system[ledger.EXTERNAL_BANK], -amount),
                                  Posting(target, amount)])  # fmt: skip
            c.execute("INSERT INTO deposits VALUES (?, ?)", (cb["bank_ref"], tid))
            self._emit(c, tid)
            return "credited" if acct else "suspense"
        t = self._transfer(c, cb["payment_id"])
        if parse_minor(cb["amount_minor"]) != t["amount"]:
            return "amount_mismatch"  # never post a bank figure that disagrees; recon reports it
        if kind == "payment.settled":
            if t["status"] not in ("pending", "submitted"):
                return "ignored"  # e.g. already settled; a failed one is a reconciliation break
            ledger.post(c, entry_id=self.ids.new("ent"), kind="payout_settle", transfer_id=t["id"],
                        currency=CURRENCY, now=now,
                        postings=[Posting(self.system[ledger.IN_FLIGHT], -(t["amount"] + t["fee"])),
                                  Posting(self.system[ledger.EXTERNAL_BANK], t["amount"]),
                                  Posting(self.system[ledger.FEE_REVENUE], t["fee"])])  # fmt: skip
            self._set_status(c, t, "settled")
            return "settled"
        if kind == "payment.rejected":
            if t["status"] not in ("pending", "submitted"):
                return "ignored"
            self._release(c, t, "bank_rejected")
            return "released"
        if kind == "payment.returned":
            if t["status"] != "settled":
                return "ignored"
            settle = c.execute("SELECT id FROM entries WHERE transfer_id = ? AND kind = "
                               "'payout_settle'", (t["id"],)).fetchone()  # fmt: skip
            ledger.post(c, entry_id=self.ids.new("ent"), kind="payout_return", transfer_id=t["id"],
                        currency=CURRENCY, now=now, corrects=settle["id"],
                        postings=[Posting(self.system[ledger.EXTERNAL_BANK], -t["amount"]),
                                  Posting(self.system[ledger.FEE_REVENUE], -t["fee"]),
                                  Posting(t["source_account"], t["amount"] + t["fee"])])  # fmt: skip
            self._set_status(c, t, "returned", failure=cb.get("return_code") or "returned")
            return "returned"
        return "unknown_type"

    # -- helpers ----------------------------------------------------------------------------

    def _own_account(self, c: sqlite3.Connection, tenant_id: str, account_id: object) -> sqlite3.Row:
        row = c.execute("SELECT * FROM accounts WHERE id = ? AND tenant_id = ? AND kind = ?",
                        (account_id, tenant_id, ledger.CUSTOMER)).fetchone()  # fmt: skip
        if row is None:
            raise ApiError(404, "not_found", "account not found")
        if row["status"] != "active":
            raise ApiError(409, "account_not_active", "account is not active")
        return row

    def _transfer(self, c: sqlite3.Connection, transfer_id: str) -> sqlite3.Row:
        row = c.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "transfer not found")
        return row

    def _insert_transfer(self, c, tid, tenant_id, kind, status, source, destination, amount, fee,
                         now, failure=None) -> None:  # fmt: skip
        c.execute("INSERT INTO transfers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                  (tid, tenant_id, kind, status, source, destination, amount, fee, CURRENCY,
                   failure, now, now))  # fmt: skip

    def _set_status(self, c: sqlite3.Connection, t: sqlite3.Row, status: str,
                    failure: str | None = None) -> None:  # fmt: skip
        if status not in TRANSITIONS[t["status"]]:
            raise ApiError(409, "illegal_transition", f"{t['status']} -> {status}")
        c.execute("UPDATE transfers SET status = ?, failure = COALESCE(?, failure), "
                  "version = version + 1, updated_at = ? WHERE id = ?",
                  (status, failure, self.clock.iso(), t["id"]))  # fmt: skip
        self._emit(c, t["id"])

    def _move(self, c: sqlite3.Connection, t: sqlite3.Row, status: str) -> None:
        self._set_status(c, t, status)

    def _release(self, c: sqlite3.Connection, t: sqlite3.Row, reason: str) -> None:
        """The bank will not pay: give the reserve back with a correcting entry (FM-11)."""
        reserve = c.execute("SELECT id FROM entries WHERE transfer_id = ? AND kind = "
                            "'payout_reserve'", (t["id"],)).fetchone()  # fmt: skip
        ledger.post(c, entry_id=self.ids.new("ent"), kind="payout_release", transfer_id=t["id"],
                    currency=CURRENCY, now=self.clock.iso(), corrects=reserve["id"],
                    postings=[Posting(self.system[ledger.IN_FLIGHT], -(t["amount"] + t["fee"])),
                              Posting(t["source_account"], t["amount"] + t["fee"])])  # fmt: skip
        self._set_status(c, t, "failed", failure=reason)

    def _emit(self, c: sqlite3.Connection, transfer_id: str) -> None:
        """Transactional outbox: the event is committed with the change it describes (INV-13)."""
        t = self._transfer(c, transfer_id)
        payload = {"event_id": self.ids.new("evt"), "type": "transfer.status_changed",
                   "schema_version": 1, "transfer_id": t["id"], "tenant_id": t["tenant_id"],
                   "kind": t["kind"], "status": t["status"], "version": t["version"],
                   "amount_minor": fmt_minor(t["amount"]), "fee_minor": fmt_minor(t["fee"]),
                   "currency": t["currency"], "failure": t["failure"],
                   "occurred_at": self.clock.iso()}  # fmt: skip
        c.execute("INSERT INTO outbox (id, topic, key, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                  (payload["event_id"], TOPIC, t["id"], json.dumps(payload), self.clock.iso()))  # fmt: skip

    def _transfer_view(self, c: sqlite3.Connection, tid: str) -> dict:
        t = self._transfer(c, tid)
        return {"id": t["id"], "kind": t["kind"], "status": t["status"],
                "source_account_id": t["source_account"], "destination": t["destination"],
                "amount_minor": fmt_minor(t["amount"]), "fee_minor": fmt_minor(t["fee"]),
                "currency": t["currency"], "failure": t["failure"], "version": t["version"],
                "created_at": t["created_at"], "updated_at": t["updated_at"]}  # fmt: skip
