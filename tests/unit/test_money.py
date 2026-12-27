"""Money parsing, fees and allocation: integer cents only (src: docs/invariants.md)."""

from __future__ import annotations

import pytest

from paysys.money import MAX_MINOR, MoneyError, allocate, fee_for, fmt_minor, parse_minor

pytestmark = [pytest.mark.invariant("INV-05")]


@pytest.mark.p0
@pytest.mark.parametrize("raw, want", [("1", 1), ("125000", 125000), (str(MAX_MINOR), MAX_MINOR)])
def test_parse_minor_accepts_plain_digit_strings(raw, want):
    assert parse_minor(raw) == want
    assert type(parse_minor(raw)) is int


@pytest.mark.p0
@pytest.mark.failure_mode("FM-17")
@pytest.mark.parametrize(
    "raw",
    ["0", "-1", "+1", "1.0", "1e3", " 1", "1 ", "01", "", "١٢٣", "１２", str(MAX_MINOR + 1),
     1.5, 100, None, True, "0x10", "1_000", "١"],
)  # fmt: skip
def test_parse_minor_refuses_anything_that_is_not_plain_positive_cents(raw):
    with pytest.raises(MoneyError):
        parse_minor(raw)


@pytest.mark.p1
def test_parse_minor_zero_only_when_allowed():
    assert parse_minor("0", allow_zero=True) == 0


@pytest.mark.p1
def test_fmt_minor_refuses_floats():
    with pytest.raises(TypeError):
        fmt_minor(1.0)  # type: ignore[arg-type]


@pytest.mark.p0
@pytest.mark.invariant("INV-15")
@pytest.mark.parametrize(
    "amount, flat, bps, maximum, want",
    [(0, 25, 10, None, 25), (5000, 25, 10, None, 30), (4999, 0, 10, None, 5),  # 4.999 -> 5
     (4995, 0, 10, None, 5), (4994, 0, 10, None, 5), (4949, 0, 10, None, 5), (4950, 0, 10, None, 5),
     (4949_00, 0, 10, None, 495), (10**9, 25, 10, 2500, 2500), (1, 0, 10_000, None, 1)],
)  # fmt: skip
def test_fee_formula_rounds_half_up_in_integers(amount, flat, bps, maximum, want):
    assert fee_for(amount, flat=flat, bps=bps, maximum=maximum) == want


@pytest.mark.p1
@pytest.mark.invariant("INV-15")
def test_fee_minimum_applies():
    assert fee_for(1, flat=0, bps=10, minimum=50) == 50


@pytest.mark.p0
@pytest.mark.invariant("INV-15")
@pytest.mark.parametrize("total, weights", [(100, [1, 1, 1]), (1, [1, 1]), (0, [3, 7]),
                                            (99_999, [33, 33, 34]), (7, [0, 1])])  # fmt: skip
def test_allocate_parts_sum_exactly_to_total(total, weights):
    parts = allocate(total, weights)
    assert sum(parts) == total
    assert all(p >= 0 for p in parts)
    assert all(parts[i] == 0 for i, w in enumerate(weights) if w == 0)


@pytest.mark.p1
@pytest.mark.parametrize("total, weights", [(-1, [1]), (1, []), (1, [0, 0]), (1, [-1, 2])])
def test_allocate_refuses_bad_input(total, weights):
    with pytest.raises(MoneyError):
        allocate(total, weights)
