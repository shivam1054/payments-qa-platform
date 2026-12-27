"""Random posting attempts against the real ledger: whatever is accepted keeps the books
balanced; whatever is refused leaves no trace."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from paysys import ledger
from paysys.ledger import LedgerError, Posting
from paysys.store import Store

ACCOUNTS = ["c1", "c2", "c3", "ext", "fee"]
posting = st.tuples(st.sampled_from(ACCOUNTS), st.integers(min_value=-10_000, max_value=10_000))


@pytest.mark.p0
@pytest.mark.invariant("INV-01", "INV-02", "INV-03", "INV-04", "INV-09")
@settings(max_examples=60, deadline=None)
@given(st.lists(st.lists(posting, min_size=1, max_size=4), min_size=1, max_size=25))
def test_any_sequence_of_posting_attempts_keeps_the_books_consistent(attempts):
    with tempfile.TemporaryDirectory() as d:
        s = Store(Path(d) / "l.db")
        with s.tx() as c:
            for a in ACCOUNTS:
                kind = "customer" if a.startswith("c") else "external_bank"
                c.execute("INSERT INTO accounts VALUES (?, 't', ?, 'USD', 'active', 0, 'now')", (a, kind))
        for i, att in enumerate(attempts):
            postings = [Posting(a, n) for a, n in att]
            if sum(n for _, n in att) != 0:  # make about half of them balanced
                postings.append(Posting("ext", -sum(n for _, n in att)))
            try:
                with s.tx() as c:
                    ledger.post(c, entry_id=f"e{i}", kind="t", postings=postings, currency="USD", now="now")
            except LedgerError:
                pass
        c = s.read()
        bal = {r["id"]: r for r in c.execute("SELECT * FROM accounts")}
        journal = {a: c.execute("SELECT COALESCE(SUM(amount),0) FROM postings WHERE account_id=?",
                                (a,)).fetchone()[0] for a in ACCOUNTS}  # fmt: skip
        assert sum(r["balance"] for r in bal.values()) == 0
        assert all(bal[a]["balance"] == journal[a] for a in ACCOUNTS)
        assert all(bal[a]["balance"] >= 0 for a in ACCOUNTS if a.startswith("c"))
        assert ledger.verify_chain(c) == []
        s.close()
