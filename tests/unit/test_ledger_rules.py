"""Posting rules enforced at the one place postings are written (src: src/paysys/ledger.py)."""

from __future__ import annotations

import pytest

from paysys import ledger
from paysys.ledger import LedgerError, Posting
from paysys.service import TRANSITIONS
from paysys.store import Store


@pytest.fixture
def db(tmp_path):
    s = Store(tmp_path / "l.db")
    with s.tx() as c:
        for aid, kind, cur in (("a", "customer", "USD"), ("b", "customer", "USD"),
                               ("x", "external_bank", "USD"), ("e", "customer", "EUR")):  # fmt: skip
            c.execute("INSERT INTO accounts VALUES (?, 't', ?, ?, 'active', 0, 'now')", (aid, kind, cur))
    return s


def _post(s, postings, currency="USD", eid="e1", corrects=None):
    with s.tx() as c:
        ledger.post(c, entry_id=eid, kind="test", postings=postings, currency=currency, now="now",
                    corrects=corrects)  # fmt: skip


@pytest.mark.p0
@pytest.mark.invariant("INV-01", "INV-03")
def test_balanced_entry_moves_cached_balances(db):
    _post(db, [Posting("x", -100), Posting("a", 100)])
    bal = {r["id"]: r["balance"] for r in db.read().execute("SELECT id, balance FROM accounts")}
    assert (bal["a"], bal["x"]) == (100, -100)


@pytest.mark.p0
@pytest.mark.invariant("INV-01")
@pytest.mark.parametrize("postings", [[Posting("x", -100), Posting("a", 99)], [Posting("a", 0)]])
def test_unbalanced_entry_is_refused_and_nothing_is_written(db, postings):
    with pytest.raises(LedgerError) as e:
        _post(db, postings)
    assert e.value.code == "unbalanced"
    assert db.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


@pytest.mark.p0
@pytest.mark.invariant("INV-05")
def test_float_posting_is_refused(db):
    with pytest.raises(LedgerError) as e:
        _post(db, [Posting("x", -1.5), Posting("a", 1.5)])  # type: ignore[arg-type]
    assert e.value.code == "not_integer"


@pytest.mark.p0
@pytest.mark.invariant("INV-04")
def test_customer_account_cannot_go_negative(db):
    with pytest.raises(LedgerError) as e:
        _post(db, [Posting("a", -1), Posting("b", 1)])
    assert e.value.code == "insufficient_funds"


@pytest.mark.p1
@pytest.mark.parametrize("postings, code", [([Posting("x", -1), Posting("zz", 1)], "unknown_account"),
                                            ([Posting("x", -1), Posting("e", 1)], "currency_mismatch")])  # fmt: skip
def test_unknown_account_and_currency_mismatch_are_refused(db, postings, code):
    with pytest.raises(LedgerError) as e:
        _post(db, postings)
    assert e.value.code == code


@pytest.mark.p0
@pytest.mark.invariant("INV-09")
@pytest.mark.parametrize("tamper", [
    "UPDATE postings SET amount = amount * 2",
    "UPDATE entries SET kind = 'other' WHERE id = 'e1'",
    "DELETE FROM entries WHERE id = 'e1'",
    "UPDATE postings SET account_id = 'b' WHERE account_id = 'a'",
])  # fmt: skip
def test_any_edit_to_history_breaks_the_hash_chain(db, tamper):
    _post(db, [Posting("x", -100), Posting("a", 100)], eid="e1")
    _post(db, [Posting("x", -50), Posting("a", 50)], eid="e2")
    assert ledger.verify_chain(db.read()) == []
    with db.tx() as c:
        c.execute(tamper)
    assert ledger.verify_chain(db.read()), "tampering went unnoticed"


@pytest.mark.p1
@pytest.mark.invariant("INV-12")
def test_terminal_statuses_have_no_way_out():
    assert TRANSITIONS["failed"] == set()
    assert TRANSITIONS["returned"] == set()
    assert "pending" not in set().union(*TRANSITIONS.values()), "nothing goes back to pending"
