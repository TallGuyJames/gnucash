"""Text, dates and amounts as banks write them. Money stays a decimal string."""
import datetime
import re

MAX_ROWS = 5000
MAX_TEXT = 500

_JUNK = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff"
                   r"\ud800-\udfff\ufffe\uffff]+")


class ParseError(Exception):
    """The whole file is refused. The message is shown to the person."""


def too_many():
    return ParseError(f"This file has more than {MAX_ROWS} transactions. "
                      "Download a shorter period from your bank.")


def decode(data, declared=None):
    """Text in whatever encoding it really is. Banks often declare the wrong one."""
    for mark, name in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"),
                       (b"\xfe\xff", "utf-16-be")):
        if data.startswith(mark):
            try:
                return data[len(mark):].decode(name)
            except UnicodeDecodeError:
                raise ParseError("The text in this file is damaged.") from None
    if b"\0" in data:
        raise ParseError("This is not a text file. Choose an OFX, QFX, QIF or CSV file.")
    for name in ("utf-8", declared):
        try:
            if name:
                return data.decode(name)
        except UnicodeDecodeError:
            pass
    return data.decode("cp1252", "replace")


def clean(text, limit=MAX_TEXT):
    """One line, no control or direction-changing characters."""
    return " ".join(_JUNK.sub(" ", text or "").split())[:limit].strip()


# Amounts

_NUMBER = re.compile(r"[0-9]{1,18}|[0-9]{0,18}\.[0-9]{1,18}|[0-9]{1,18}\.")


def _strip_sign(text):
    """(digits and separators only, negative?), or None if anything unexpected is left."""
    text = re.sub(r"[\s\u00a0\u202f'’]", "", text).replace("\u2212", "-").upper()
    negative = False
    if text.startswith("(") and text.endswith(")"):
        text, negative = text[1:-1], True
    if match := re.fullmatch(r"(.*?)(CR|DR)", text):
        text, negative = match[1], negative != (match[2] == "DR")
    text = re.sub(r"^([-+]?)([$€£¥]|[A-Z]{3})", r"\1", text)
    text = re.sub(r"([$€£¥]|[A-Z]{3})([-+]?)$", r"\2", text)
    if match := re.fullmatch(r"([-+]?)([$€£¥]?)([0-9.,]+)([-+]?)", text):
        if match[1] and match[4]:
            return None
        return match[3], negative != ("-" in match[1] + match[4])
    return None


def decimal_mark(texts):
    """"." or ",", or None if the numbers do not say, as in "1,234"."""
    dots = commas = False
    for text in texts:
        digits = (_strip_sign(text) or ("",))[0]
        dot, comma = digits.rfind("."), digits.rfind(",")
        last = max(dot, comma)
        if last < 0:
            continue
        mark = digits[last]
        if min(dot, comma) < 0:
            if digits.count(mark) > 1:  # can only be thousands
                mark = "," if mark == "." else "."
            elif len(digits) - last - 1 == 3 and 1 <= last <= 3:
                continue
        dots, commas = dots or mark == ".", commas or mark == ","
    if dots and commas:
        raise ParseError("Some amounts use a decimal point and others a decimal comma.")
    return "." if dots else "," if commas else None


def amount(text, mark="."):
    """Canonical decimal string, or None if this is not an amount."""
    parts = _strip_sign(text)
    if parts is None:
        return None
    digits, negative = parts
    other = "," if mark == "." else "."
    whole, dot, fraction = digits.partition(mark)
    if other in fraction or mark in fraction:
        return None
    if other in whole:
        groups = whole.split(other)
        # Two-digit groups are normal in India.
        if (not 1 <= len(groups[0]) <= 3 or len(groups[-1]) != 3
                or any(len(group) not in (2, 3) for group in groups[1:-1])):
            return None
        whole = "".join(groups)
    if not _NUMBER.fullmatch(whole + (f".{fraction}" if dot else "")):
        return None
    whole, fraction = whole.lstrip("0") or "0", fraction.rstrip("0")
    text = f"{whole}.{fraction.ljust(2, '0')}"
    return "-" + text if negative and text.strip("0.") else text


def negate(text):
    return text if not text.strip("0.") else text[1:] if text.startswith("-") else "-" + text


# Dates

_MONTHS = {name: number for number, name in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_NUMERIC = re.compile(r"\s*([0-9]{1,4})\s*[-/. ']\s*([0-9]{1,2})\s*([-/. '])\s*([0-9]{1,4})(?![0-9])")
_PACKED = re.compile(r"\s*([0-9]{4})([0-9]{2})([0-9]{2})(?![0-9])")
_WORDS = re.compile(r"\s*(?:([0-9]{1,2})[-/. ]*([a-z]{3})[a-z]*|([a-z]{3})[a-z]*[-/. ]*([0-9]{1,2}))"
                    r"[-/., ]*([0-9]{4}|[0-9]{2})(?![0-9])", re.IGNORECASE)
ORDERS = ("ymd", "mdy", "dmy")


def _year(text, century=False):
    year = int(text)
    if len(text) > 2:
        return year
    return 2000 + year if century or year < 70 else 1900 + year


def _make(year, month, day):
    try:
        made = datetime.date(year, month, day)
    except ValueError:
        return None
    return made.isoformat() if 1900 <= year <= 2200 else None


def _read_date(text, order):
    if match := _PACKED.match(text):
        return _make(*map(int, match.groups()))
    if match := _WORDS.match(text):
        month = _MONTHS.get((match[2] or match[3]).lower())
        return month and _make(_year(match[5]), month, int(match[1] or match[4]))
    if match := _NUMERIC.match(text):
        first, second, mark, third = match.groups()
        if len(first) == 4:
            return _make(int(first), int(second), int(third))
        if order == "ymd":
            return _make(_year(first), int(second), int(third))
        if len(first) > 2:
            return None
        month, day = (first, second) if order == "mdy" else (second, first)
        return _make(_year(third, mark == "'"), int(month), int(day))
    return None


def dates(texts, order=None):
    """(ISO dates or None for each text, True if day and month could be either way round)."""
    if order:
        return [_read_date(text, order) for text in texts], False
    tried = {order: [_read_date(text, order) for text in texts] for order in ("mdy", "dmy")}
    bad = {order: found.count(None) for order, found in tried.items()}
    best = tried[min(tried, key=bad.get)]
    # Dates that only one order can read settle it, unless others say the opposite.
    pairs = list(zip(tried["mdy"], tried["dmy"]))
    only_mdy, only_dmy = (any(pair[n] and not pair[1 - n] for pair in pairs) for n in (0, 1))
    ambiguous = tried["mdy"] != tried["dmy"] and only_mdy == only_dmy
    # 26/01/05 may start with the year. The right order gives dates that are close together.
    year_first = [_read_date(text, "ymd") for text in texts]
    if (year_first != best and any(best) and year_first.count(None) <= best.count(None)
            and _spread(year_first) <= _spread(best)):
        ambiguous = True
    return best, ambiguous


def _spread(found):
    days = [datetime.date.fromisoformat(day) for day in found if day]
    return max(days) - min(days)


# Results

def row(number, date, value, description="", memo="", num="", fitid="", category=""):
    """One transaction. `problem` says why it cannot be imported, or is null."""
    description, memo = clean(description), clean(memo)
    problem = ("The date cannot be read." if not date
               else "The amount cannot be read." if value is None else None)
    return {"row": number, "date": date, "amount": value,
            "description": description or memo or "Bank transaction",
            "memo": "" if memo == description else memo, "num": clean(num, 50),
            "fitid": clean(fitid, 255), "category": clean(category), "problem": problem}


def check_ids(rows, warnings):
    """Some banks reuse ids. An id seen on different payments says nothing, so drop it."""
    seen = {}
    for each in rows:
        if each["fitid"]:
            seen.setdefault(each["fitid"], set()).add(
                (each["date"], each["amount"], each["description"]))
    reused = {fitid for fitid, contents in seen.items() if len(contents) > 1}
    for each in rows:
        if each["fitid"] in reused or not each["fitid"].strip("0"):
            each["fitid"] = ""
    left = [each["fitid"] for each in rows if each["fitid"]]
    if len(set(left)) < len(left):
        warnings.append("Some rows are listed twice with the same id, date and amount. If that "
                        "was one payment, skip one of them.")
    if reused:
        warnings.append("The bank used the same id for different transactions, so those ids "
                        "were ignored. Check for duplicates by hand.")


def statement(rows, warnings, name="", bank_id=(), currency=None, ending_balance=None,
              ending_date=None):
    check_ids(rows, warnings)
    return {"name": clean(name), "bank_id": [clean(part, 64) for part in bank_id],
            "currency": currency, "ending_balance": ending_balance,
            "ending_date": ending_date, "rows": rows, "warnings": warnings}
