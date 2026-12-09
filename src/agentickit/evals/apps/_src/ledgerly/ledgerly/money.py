"""Money helpers. All amounts are integer cents (paise); never use floats
for stored values.

Tax is expressed in basis points (1800 bps = 18%).
"""

from ledgerly.errors import ValidationError

BPS_DENOMINATOR = 10_000


def parse_amount(text):
    """Parse a user-typed amount such as ``"1250"``, ``"1,250.50"`` or
    ``"₹99.99"`` into integer cents.
    """
    if text is None:
        raise ValidationError("amount is required")
    cleaned = str(text).strip().replace(",", "").replace("₹", "").replace("Rs.", "")
    cleaned = cleaned.strip()
    negative = cleaned.startswith("-")
    if negative:
        cleaned = cleaned[1:]
    if not cleaned:
        raise ValidationError("amount is required")
    whole, _, frac = cleaned.partition(".")
    if not whole:
        whole = "0"
    if not whole.isdigit() or (frac and not frac.isdigit()):
        raise ValidationError("not a valid amount: %r" % text)
    if len(frac) > 2:
        raise ValidationError("amounts have at most two decimal places: %r" % text)
    cents = int(whole) * 100 + (int(frac) if frac else 0)
    return -cents if negative else cents


def format_cents(cents):
    """``123450`` -> ``"1234.50"``; negative amounts keep their sign."""
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    return "%s%d.%02d" % (sign, cents // 100, cents % 100)


def apply_bps(amount_cents, bps):
    """Return ``amount * bps / 10000`` rounded to whole cents."""
    if bps < 0:
        raise ValidationError("rate cannot be negative")
    return int(round(amount_cents * bps / BPS_DENOMINATOR))


def line_total(quantity, unit_price_cents):
    return int(quantity) * int(unit_price_cents)


def validate_bps(bps):
    try:
        value = int(bps)
    except (TypeError, ValueError):
        raise ValidationError("tax_bps must be an integer")
    if not 0 <= value <= BPS_DENOMINATOR:
        raise ValidationError("tax_bps must be between 0 and 10000")
    return value
