"""Conversion between plain strings and engine values. Integers only, never float."""
import datetime
import hashlib
import json
import re

from gnucash import GncNumeric

from .errors import OpError, invalid

_DECIMAL = re.compile(r"([+-]?)([0-9]{1,18})(?:\.([0-9]{1,18}))?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
MAX_UNITS = 10 ** 17  # leaves room to add up many amounts inside the engine's 64 bits


class _Unset:
    def __repr__(self):
        return "UNSET"

    def __bool__(self):
        return False


UNSET = _Unset()  # "not supplied", where None is a meaningful value


def _split_decimal(text, field):
    match = _DECIMAL.fullmatch(text) if isinstance(text, str) else None
    if not match:
        raise invalid('Enter an amount like "60.00".', field)
    sign, whole, fraction = match.groups()
    fraction = fraction or ""
    number = int(whole + fraction)
    return (-number if sign == "-" else number), 10 ** len(fraction)


def parse_amount(text, fraction, field=None):
    """Exact GncNumeric with denominator `fraction` (100 for cents), or OpError."""
    number, denom = _split_decimal(text, field)
    scaled, rest = divmod(number * fraction, denom)
    if rest:
        raise invalid(f"Use steps of {format_ratio(1, fraction)} or larger.", field)
    if abs(scaled) >= MAX_UNITS:
        raise invalid("That amount is too large.", field)
    return GncNumeric(scaled, fraction)


def parse_decimal(text, field=None):
    """Exact GncNumeric with whatever precision was typed (prices, search limits)."""
    number, denom = _split_decimal(text, field)
    if abs(number) >= MAX_UNITS:
        raise invalid("That number is too large.", field)
    return GncNumeric(number, denom)


def format_ratio(num, denom, fraction=1):
    if denom < 0:  # the engine's notation for a whole multiple
        num, denom = num * -denom, 1
    places = 0
    while 10 ** places % denom or 10 ** places < fraction:
        places += 1
        if places > 18:
            return f"{num}/{denom}"  # not a finite decimal, so do not round it
    digits = str(abs(num) * 10 ** places // denom).rjust(places + 1, "0")
    sign = "-" if num < 0 else ""
    return sign + (f"{digits[:-places]}.{digits[-places:]}" if places else digits)


def format_amount(value, fraction=1):
    """Decimal string with at least the places `fraction` implies: 6000/100 -> "60.00"."""
    return format_ratio(value.num(), value.denom(), fraction)


def parse_date(text, field="date"):
    if isinstance(text, str) and _DATE.fullmatch(text):
        try:
            value = datetime.date.fromisoformat(text)
            if value.year >= 1400:  # the engine's earliest year
                return value
        except ValueError:
            pass
    raise invalid("Enter a date as YYYY-MM-DD.", field)


def parse_text(value, field, required=False, limit=2048):
    if value is None:
        value = ""
    if not isinstance(value, str) or _CONTROL.search(value):
        raise invalid("That text contains characters that cannot be saved.", field)
    if len(value) > limit:
        raise invalid(f"Use at most {limit} characters.", field)
    if required and not value.strip():
        raise invalid("This cannot be empty.", field)
    return value.strip()


def parse_bool(value, field):
    if not isinstance(value, bool):
        raise invalid("This must be true or false.", field)
    return value


def parse_limit(value):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 1000:
        raise invalid("The page size must be between 1 and 1000.", "limit")
    return value


def content_version(content):
    """Hash of an object's own content. Pass only what an editor can change."""
    text = json.dumps(content, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def check_version(given, current):
    if not isinstance(given, str) or not given:
        raise invalid("A version is required.", "version")
    if given != current:
        raise OpError("stale", "Someone else changed this. Reload it and try again.",
                      "version")
