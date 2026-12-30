"""OFX and QFX, both the old SGML style (tags left open) and the XML style.

No XML parser is used. The file is read as a flat run of tags, so there are no entities to
expand, nothing is fetched, and nesting depth does not matter.
"""
import html
import re

from .common import MAX_ROWS, ParseError, amount, clean, dates, decode, row, statement, too_many

# Only these hold other tags. Everything else is a value, closed or not.
_GROUPS = {"OFX", "BANKMSGSRSV1", "CREDITCARDMSGSRSV1", "STMTTRNRS", "CCSTMTTRNRS", "STMTRS",
           "CCSTMTRS", "INVSTMTRS", "BANKACCTFROM", "CCACCTFROM", "BANKACCTTO", "CCACCTTO",
           "BANKTRANLIST", "STMTTRN", "PAYEE", "LEDGERBAL", "AVAILBAL", "CURRENCY",
           "ORIGCURRENCY", "BANKTRANLISTP", "STMTTRNP", "INVTRANLIST", "INVBANKTRAN",
           "SONRS", "STATUS", "FI"}
_STATEMENTS = {"STMTRS", "CCSTMTRS"}
_TAG = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9_.]{0,63})[ \t\r\n]*(/?)>")
_CHARSETS = {"1252": "cp1252", "ISO-8859-1": "latin-1", "8859-1": "latin-1"}


def looks_like(data):
    head = data[:4096].replace(b"\0", b"").upper()
    return b"OFXHEADER" in head or b"<OFX>" in head


def _plain(text):
    """Turn CDATA sections into ordinary text."""
    if "<![CDATA[" not in text:
        return text
    parts, at = [], 0
    while (start := text.find("<![CDATA[", at)) >= 0:
        end = text.find("]]>", start)
        if end < 0:
            raise ParseError("This OFX file is damaged.")
        parts += [text[at:start], html.escape(text[start + 9:end])]
        at = end + 3
    return "".join([*parts, text[at:]])


def _events(text):
    """(is this an end, name, value) for each tag."""
    tag = _TAG.search(text)
    while tag:
        following = _TAG.search(text, tag.end())
        value = text[tag.end():following.start() if following else len(text)]
        yield bool(tag[1]), tag[2].upper(), "" if tag[1] else html.unescape(value.strip())
        tag = following


def _money(text):
    """OFX allows either decimal mark and no thousands, but some banks add them."""
    if "." in text and "," in text:
        return amount(text, max(".,", key=text.rfind))
    return amount(text, "," if "," in text else ".")


def _day(text):
    # The day as the bank wrote it. Converting time zones could move it.
    return dates([text[:8]], "ymd")[0][0] if text[:8].isdigit() else None


class _Statement:
    def __init__(self, card):
        self.card, self.values, self.rows = card, {}, []

    def add(self, found):
        if len(self.rows) >= MAX_ROWS:
            raise too_many()
        get = found.get
        self.rows.append(row(
            len(self.rows), _day(get("DTPOSTED") or get("DTUSER") or ""),
            _money(get("TRNAMT", "")), get("NAME") or get("PAYEE.NAME") or "", get("MEMO", ""),
            get("CHECKNUM", ""), get("FITID", "")))

    def result(self):
        get = self.values.get
        where = "CCACCTFROM" if self.card else "BANKACCTFROM"
        number = get(f"{where}.ACCTID", "")
        currency = clean(get("CURDEF", "")).upper()
        kind = "Card" if self.card else clean(get(f"{where}.ACCTTYPE", "")).capitalize()
        return statement(
            self.rows, [], name=f"{kind or 'Account'} ending {number[-4:]}" if number else kind,
            bank_id=[get(f"{where}.BANKID", ""), get(f"{where}.BRANCHID", ""), number],
            currency=currency if re.fullmatch("[A-Z]{3}", currency) else None,
            ending_balance=_money(get("LEDGERBAL.BALAMT", "")),
            ending_date=_day(get("LEDGERBAL.DTASOF", "")))


def parse(data, options=None):
    head = data[:2048].decode("latin-1").upper()
    declared = re.search(r"CHARSET:\s*([A-Z0-9-]+)|ENCODING=[\"']([A-Z0-9-]+)", head)
    declared = declared and _CHARSETS.get(declared[1] or declared[2])
    text = _plain(decode(data, declared))
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise ParseError("This is not an ordinary OFX file, so it was refused.")
    statements, stack, current, found = [], [], None, None
    investments = False
    for end, name, value in _events(text):
        if name not in _GROUPS:
            if end or not value:
                continue
            group = stack[-1] if stack else ""
            if found is not None:
                key = name if group == "STMTTRN" else f"{group}.{name}"
                found.setdefault(key, value)
            elif current:
                key = name if group in _STATEMENTS else f"{group}.{name}"
                current.values.setdefault(key, value)
            continue
        if end or name == "STMTTRN":  # some files never close a transaction
            if found is not None and name in {"STMTTRN", "BANKTRANLIST", *_STATEMENTS, "OFX"}:
                current.add(found)
                found = None
                while stack and stack[-1] in ("STMTTRN", "PAYEE", "CURRENCY", "ORIGCURRENCY",
                                              "BANKACCTTO", "CCACCTTO"):
                    stack.pop()
        if end:
            if name in stack:
                while stack.pop() != name:
                    pass
            if name in _STATEMENTS:
                current = None
            continue
        if len(stack) > 50:
            raise ParseError("This OFX file is damaged.")
        stack.append(name)
        if name in _STATEMENTS:
            current = _Statement(name == "CCSTMTRS")
            statements.append(current)
            if len(statements) > 50:
                raise ParseError("This file holds too many accounts.")
        elif name == "STMTTRN" and current:
            found = {}
        investments = investments or name == "INVSTMTRS"
    if found is not None or "OFX" in stack and re.search(r"</OFX", text, re.I) is None:
        raise ParseError("This OFX file is cut short. Download it again.")
    results = [each.result() for each in statements]
    if not results:
        raise ParseError("This file holds investments, which cannot be imported here."
                         if investments else "There is no bank or card statement in this file.")
    if investments:
        results[0]["warnings"].append("Investment transactions in this file were left out.")
    return {"statements": results, "needs": []}
