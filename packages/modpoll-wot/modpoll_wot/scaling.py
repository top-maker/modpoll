"""The conversion between a raw register value and the value of a point, in both directions."""

from decimal import Context, Decimal, localcontext
from fractions import Fraction
import math

from .simulation import DataError

# A 64-bit integer, a multiplier and an offset span fewer than 100 digits, so nothing is rounded.
_EXACT = Context(prec=200)


def exact_value(raw, multiplier=None, offset=None):
    """Return raw × multiplier + offset.

    The result for an integer is the exact Decimal; for a float it is calculated in double
    precision.
    """
    if isinstance(raw, float):
        value = raw if multiplier is None else raw * float(multiplier)
        return value if offset is None else value + float(offset)
    with localcontext(_EXACT):
        value = Decimal(raw)
        if multiplier is not None:
            value *= Decimal(str(multiplier))
        return value if offset is None else value + Decimal(str(offset))


def scaled_value(raw, multiplier=None, offset=None):
    """Return the number that Modpoll shows for the raw value of a point with an offset.

    An integer raw value gives an int when the multiplier and the offset are whole numbers,
    and otherwise the double nearest to the exact value.
    """
    exact = exact_value(raw, multiplier, offset)
    if isinstance(raw, float) or not _whole(multiplier, offset):
        return float(exact)
    return int(exact)


def _whole(*numbers):
    return all(
        number is None or Fraction(str(number)).denominator == 1 for number in numbers
    )


def exact_raw(value, multiplier=None, offset=None):
    """Return the exact raw Fraction behind a value, or None when the multiplier is zero.

    With a zero multiplier only the offset itself is a value.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise DataError(f"expected a number, got {value!r}")
    if isinstance(value, float) and not math.isfinite(value):
        raise DataError(f"expected a finite number, got {value!r}")
    factor = Fraction(1 if multiplier is None else str(multiplier))
    shifted = Fraction(str(value)) - Fraction(0 if offset is None else str(offset))
    if factor == 0:
        if shifted == 0:
            return None
        if offset is None:
            raise DataError("a zero multiplier only represents zero")
        raise DataError(f"a zero multiplier only represents the offset {offset}")
    return shifted / factor


def scaled_raw(value, multiplier=None, offset=None):
    """Return the raw integer behind the value of a point.

    A value is accepted when it is raw × multiplier + offset exactly in decimal (230.1 with
    0.1), or exactly the float Modpoll computes: float(raw) * float(multiplier) without an
    offset (230.10000000000002 with 0.1), and the double nearest to the exact value with one.
    Anything else raises DataError; there is no tolerance threshold.
    """
    multiplier = 1 if multiplier is None else multiplier
    quotient = exact_raw(value, multiplier, offset)
    if quotient is None:
        return 0
    raw = round(quotient)
    if quotient == raw:
        return raw
    if offset is None:
        if float(raw) * float(Fraction(str(multiplier))) == value:
            return raw
        raise DataError(f"{value!r} is not an integer multiple of {multiplier}")
    # The double itself, not its shortest decimal, is nearest to the raw value it came from.
    raw = round(exact_raw(Fraction(value), multiplier, offset))
    if scaled_value(raw, multiplier, offset) == value:
        return raw
    raise DataError(
        f"{value!r} is not an integer multiple of {multiplier} "
        f"plus the offset {offset}"
    )
