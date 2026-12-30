"""CSV and similar, with a mapping that says which column is which.

mapping: {delimiter, skip, date, description, amount | money_in, money_out, memo, num,
          category, fitid, date_format, decimal, negate}
Columns are numbers from 0. `skip` is how many lines to leave out at the top.
"""
import csv
import io
import re

from .common import (MAX_ROWS, ORDERS, ParseError, amount, clean, dates, decimal_mark, decode,
                     negate, row, statement, too_many)

COLUMNS = ("date", "description", "amount", "money_in", "money_out", "memo", "num", "category",
           "fitid")
_DELIMITERS = ",;\t|"
_MAX_COLUMNS = 100
_GUESSES = (  # first match wins, so the more exact names come first
    ("fitid", r"(transaction|reference|bank)[ _]?id|fitid"),
    ("date", r"(posting|posted|booking|transaction|trans\.?|value)?[ _]?date|datum|fecha"),
    ("money_in", r"credits?|credit amount|deposits?|deposit amount|money in|paid in"),
    ("money_out", r"debits?|debit amount|withdrawals?|withdrawal amount|money out|paid out"),
    ("amount", r"(transaction )?amount( .*)?|value|betrag|importe|montant"),
    ("num", r"(check|cheque)( ?(number|no\.?|#|num))?|number"),
    ("memo", r"memo|notes?|details|extended description|reference"),
    ("category", r"category"),
    ("description", r"(transaction )?description|payee|name|merchant|narrative|text"),
)


def _table(text, delimiter):
    csv.field_size_limit(10_000)
    table = []
    try:
        for record in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            if len(record) > _MAX_COLUMNS:
                raise ParseError("This file has too many columns.")
            if any(cell.strip() for cell in record):
                table.append(record)
                if len(table) > MAX_ROWS + 50:
                    raise too_many()
    except csv.Error:
        raise ParseError("This CSV file is damaged: a value is too long or never ends.") from None
    return table


def _guess_delimiter(text):
    lines = [line for line in text[:20000].splitlines() if line.strip()][:30]

    def score(delimiter):
        counts = [line.count(delimiter) for line in lines]
        usual = max(set(counts), key=lambda n: (counts.count(n), n), default=0)
        return bool(usual) * counts.count(usual), usual
    return max(_DELIMITERS, key=score)


def _guess(table):
    """Find the heading line by its words, and the columns from it."""
    for index, record in enumerate(table[:20]):
        mapping = {}
        for name, pattern in _GUESSES:
            for column, cell in enumerate(record):
                if column not in mapping.values() and re.fullmatch(
                        pattern, clean(cell).lower()):
                    mapping[name] = column
                    break
        if "date" in mapping and mapping.keys() & {"amount", "money_in", "money_out"}:
            if "amount" in mapping:
                mapping.pop("money_in", None)
                mapping.pop("money_out", None)
            return mapping | {"skip": index + 1}
    return {}


def _check(mapping, width):
    for name in COLUMNS:
        column = mapping.get(name)
        if column is not None and not 0 <= column < width:
            raise ParseError("The saved columns do not fit this file. Choose them again.")
    if mapping.get("date") is None:
        return ["date"]
    if mapping.get("amount") is None and mapping.get("money_in") is None \
            and mapping.get("money_out") is None:
        return ["amount"]
    return []


def parse(data, options=None):
    text = decode(data)
    given = {key: value for key, value in (options or {}).items() if value is not None}
    delimiter = given.get("delimiter") or _guess_delimiter(text)
    if delimiter not in _DELIMITERS or len(delimiter) != 1:
        raise ParseError("Choose comma, semicolon, tab or bar as the separator.")
    table = _table(text, delimiter)
    if not table:
        raise ParseError("The file is empty.")
    width = max(map(len, table))
    chosen = any(name in given for name in COLUMNS)
    mapping = {"delimiter": delimiter, "skip": 0} | ({} if chosen else _guess(table)) | given
    if mapping.get("date_format") not in (None, *ORDERS):
        raise ParseError("Choose a date format.")
    needs = _check(mapping, width)
    rows, warnings = [], []
    if not needs:
        body = table[mapping["skip"]:]
        if len(body) > MAX_ROWS:
            raise too_many()

        def column(name):
            index = mapping.get(name)
            return [record[index] if index is not None and index < len(record) else ""
                    for record in body]
        days, ambiguous = dates(column("date"), mapping.get("date_format"))
        if ambiguous:
            needs.append("date_format")
        money = {name: column(name) for name in ("amount", "money_in", "money_out")}
        texts = [text for values in money.values() for text in values]
        mark = mapping.get("decimal") or decimal_mark(texts)
        if mark is None and any("," in text or "." in text for text in texts):
            needs.append("decimal")
        out = [value for value in (amount(text, mark or ".") for text in money["money_out"])
               if value and value.strip("-0.")]
        if len({value.startswith("-") for value in out}) == 2:
            warnings.append("Some amounts in the money out column have a minus sign and others do "
                            "not. All were read as money out. If any is a refund, skip it here "
                            "and enter it yourself.")
        others = {name: column(name) for name in ("description", "memo", "num", "category",
                                                  "fitid")}
        for number, day in enumerate(days):
            value = _value({name: values[number] for name, values in money.items()},
                           mapping.get("amount") is not None, mark or ".")
            if mapping.get("negate") and value is not None:
                value = negate(value)
            rows.append(row(number, day, value,
                            **{name: values[number] for name, values in others.items()}))
    return {"statements": [statement(rows, warnings)], "needs": needs,
            "csv": {"mapping": mapping, "width": width,
                    "header": [clean(cell, 100) for cell in table[max(mapping["skip"] - 1, 0)]]
                    if mapping["skip"] else [],
                    "preview": [[clean(cell, 100) for cell in record] for record in table[:12]]}}


def _value(cells, single, mark):
    if single:
        return amount(cells["amount"], mark)
    money_in, money_out = cells["money_in"].strip(), cells["money_out"].strip()
    into = amount(money_in, mark) if money_in else "0.00"
    out = amount(money_out, mark) if money_out else "0.00"
    if into is None or out is None or not (money_in or money_out):
        return None
    if into.strip("-0.") and out.strip("-0."):
        return None  # both filled in: which one counts is a guess
    # Some banks already put a minus sign in the money out column.
    return into if into.strip("-0.") else negate(out.removeprefix("-"))
