"""Hypothesis: money rules hold for every input, not just the examples we thought of."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from paysys.money import MAX_MINOR, MoneyError, allocate, fee_for, fmt_minor, parse_minor
from paysys.service import PAYOUT_FEE

amounts = st.integers(min_value=1, max_value=MAX_MINOR)
pytestmark = [pytest.mark.invariant("INV-05", "INV-15")]


@pytest.mark.p0
@given(amounts)
def test_parse_and_format_round_trip(n):
    assert parse_minor(fmt_minor(n)) == n


@pytest.mark.p0
@pytest.mark.failure_mode("FM-17")
@given(st.text(max_size=20))
def test_parse_accepts_only_canonical_digit_strings(s):
    try:
        n = parse_minor(s)
    except MoneyError:
        return
    assert fmt_minor(n) == s, "only the canonical form is accepted"


@pytest.mark.p0
@given(st.integers(min_value=0, max_value=10**12), st.integers(min_value=0, max_value=10**12))
def test_payout_fee_is_bounded_and_never_decreases_with_amount(a, b):
    lo, hi = sorted((a, b))
    f_lo, f_hi = fee_for(lo, **PAYOUT_FEE), fee_for(hi, **PAYOUT_FEE)
    assert PAYOUT_FEE["flat"] <= f_lo <= f_hi <= PAYOUT_FEE["maximum"]


@pytest.mark.p0
@given(st.integers(min_value=0, max_value=10**12),
       st.lists(st.integers(min_value=0, max_value=1000), min_size=1, max_size=8).filter(lambda w: sum(w) > 0))  # fmt: skip
def test_allocation_loses_no_penny_and_stays_within_a_cent_of_fair(total, weights):
    parts = allocate(total, weights)
    assert sum(parts) == total
    s = sum(weights)
    for part, w in zip(parts, weights, strict=True):
        exact_floor = total * w // s
        assert exact_floor <= part <= exact_floor + 1
