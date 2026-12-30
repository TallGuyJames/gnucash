"""QIF bank, cash and card registers. Investments, prices and lists are left out."""
import re

from .common import (MAX_ROWS, ORDERS, ParseError, amount, clean, dates, decimal_mark, decode,
                     row, statement, too_many)

_KINDS = {"bank": "Bank", "cash": "Cash", "ccard": "Card", "oth a": "Asset",
          "oth l": "Liability"}


def looks_like(data):
    return re.match(rb"(\xef\xbb\xbf)?\s*!(type|account|option|clear)\b", data[:200],
                    re.IGNORECASE) is not None


class _Register:
    def __init__(self, name, kind):
        self.name, self.kind, self.records = name, kind, []


def _registers(text):
    """Split into registers of raw records, each {letter: value}."""
    registers, by_name, skipped = [], {}, set()
    mode, name, register, record = None, "", None, {}
    for number, line in enumerate(text.splitlines()):
        line = line.strip("\r\n\0 \t")
        if not line:
            continue
        if line.startswith("!"):
            header = line[1:].strip().lower()
            record = {}
            if header == "account":
                mode = "account"
            elif header.startswith("type:"):
                kind = header[5:].strip()
                mode = "rows" if kind in _KINDS else "skip"
                if mode == "skip":
                    skipped.add(clean(kind, 30))
                else:
                    register = by_name.get((name, kind))
                    if register is None:
                        register = by_name[name, kind] = _Register(name, _KINDS[kind])
                        registers.append(register)
                        if len(registers) > 50:
                            raise ParseError("This file holds too many accounts.")
            elif not header.startswith(("option:", "clear:")):
                mode = "skip"
            continue
        if line == "^":
            if mode == "account":
                name = record.get("N", "")
            elif mode == "rows" and record:
                if len(register.records) >= MAX_ROWS:
                    raise too_many()
                register.records.append(record)
            record = {}
            continue
        if mode is None:
            raise ParseError("This QIF file does not say what kind of account it is.")
        if mode != "skip":
            letter, value = line[0].upper(), line[1:].strip()
            if letter in "S$E":
                record["splits"] = record.get("splits", 0) + (letter == "S")
            else:
                record.setdefault(letter, value)
    if record and mode == "rows":
        raise ParseError("This QIF file is cut short. Download it again.")
    return registers, skipped


def parse(data, options=None):
    options = options or {}
    registers, skipped = _registers(decode(data))
    registers = [each for each in registers if each.records]
    if not registers:
        raise ParseError("This file holds investments or lists, which cannot be imported here."
                         if skipped else "There are no transactions in this file.")
    everything = [record for register in registers for record in register.records]
    order = options.get("date_format")
    if order not in (None, *ORDERS):
        raise ParseError("Choose a date format.")
    days, ambiguous = dates([record.get("D", "") for record in everything], order)
    texts = [record.get("T") or record.get("U") or "" for record in everything]
    mark = options.get("decimal") or decimal_mark(texts)
    needs = ["date_format"] if ambiguous else []
    if mark is None and any("," in text or "." in text for text in texts):
        needs.append("decimal")
    values = iter(zip(days, texts))
    results = []
    for register in registers:
        rows, split = [], 0
        for number, record in enumerate(register.records):
            day, text = next(values)
            category = record.get("L", "")
            transfer = re.fullmatch(r"\[(.+?)\](/.*)?", category)
            category = transfer[1] if transfer else category.split("/")[0]
            split += record.get("splits", 0) > 1
            rows.append(row(number, day, amount(text, mark or "."), record.get("P", ""),
                            record.get("M", ""), record.get("N", ""),
                            category="" if record.get("splits", 0) > 1 else category))
        warnings = []
        if split:
            warnings.append(f"{split} transactions are divided between categories. Each will "
                            "be added with one account. Divide them again afterwards.")
        if skipped:
            warnings.append(f"Left out of this file: {', '.join(sorted(skipped))}.")
        results.append(statement(rows, warnings, name=register.name or register.kind))
    return {"statements": results, "needs": needs}
