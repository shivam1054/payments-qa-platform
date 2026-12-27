"""Money is an integer number of minor units (cents). Never a float (INV-05).

On the wire, amounts are strings of ASCII digits ("125000" = 1,250.00 USD), which survive JSON
parsers that would turn big integers into floats.
"""

from __future__ import annotations

import re

MINOR_RE = re.compile(r"^(0|[1-9][0-9]{0,14})$")  # ASCII digits only; up to 10^15 - 1 cents
MAX_MINOR = 10**15 - 1


class MoneyError(ValueError):
    """Invalid money input. Maps to 422 at the API."""


def parse_minor(value: object, *, field: str = "amount_minor", allow_zero: bool = False) -> int:
    """Strict parser for amounts coming from outside. Rejects floats, signs, spaces, exponents,
    leading zeros, non-ASCII digits and anything above MAX_MINOR."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise MoneyError(f'{field} must be a string of digits, e.g. "1250"')
    if not value.isascii() or not MINOR_RE.match(value):
        raise MoneyError(f"{field} must be digits only, no sign, decimals or leading zeros")
    amount = int(value)
    if amount == 0 and not allow_zero:
        raise MoneyError(f"{field} must be above 0")
    return amount


def fmt_minor(amount: int) -> str:
    if not isinstance(amount, int) or isinstance(amount, bool):
        raise TypeError("money must be int minor units")
    return str(amount)


def fee_for(amount: int, *, flat: int, bps: int, minimum: int = 0, maximum: int | None = None) -> int:
    """Fee = flat + amount * bps / 10_000, rounded half up to the cent, clamped to [minimum,
    maximum]. Integer arithmetic only (INV-15)."""
    if amount < 0 or flat < 0 or bps < 0:
        raise MoneyError("fee inputs must be non-negative")
    variable = (amount * bps + 5_000) // 10_000  # half up, exact in integers
    fee = max(flat + variable, minimum)
    return min(fee, maximum) if maximum is not None else fee


def allocate(total: int, weights: list[int]) -> list[int]:
    """Split total into parts proportional to weights so the parts sum to total exactly
    (largest remainder method). Used to split a fee between platform and partner (INV-15)."""
    if total < 0 or not weights or any(w < 0 for w in weights) or sum(weights) == 0:
        raise MoneyError("allocate needs total >= 0 and non-negative weights with a positive sum")
    s = sum(weights)
    base = [total * w // s for w in weights]
    remainders = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % s), i))
    for i in remainders[: total - sum(base)]:
        base[i] += 1
    return base
