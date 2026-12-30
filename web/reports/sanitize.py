"""Make text typed by users harmless in GnuCash's report HTML.

GnuCash's reports put descriptions, account names and so on into HTML without escaping
them. Two layers deal with that:

1. `encode` swaps the five HTML special characters for their full-width forms, which sort in
   the same place, so lists keep their order. The runner applies it to every text in its
   throwaway copy of the book, so the report code never sees a special character that came
   from a user. `clean` turns them into entities at the end. Full-width characters that a user
   really typed are parked in the private-use area meanwhile.
2. `clean` rebuilds the page from a short list of allowed tags and attributes. Scripts, links,
   images and anything that could load a URL do not survive.
"""

import re
from html import escape
from html.parser import HTMLParser

_SPECIAL = "<>&\"'"
_WIDE = "\uff1c\uff1e\uff06\uff02\uff07"
_COLON = "\uff1a"
_PARKED = "\ue0f0\ue0f1\ue0f2\ue0f3\ue0f4\ue0f5"
CHANGED = _SPECIAL + _WIDE + _COLON  # what `encode` touches
_ENCODE = str.maketrans(CHANGED, _WIDE + _PARKED)
_DECODE = str.maketrans(
    dict(zip(_PARKED, _WIDE + _COLON)) | {_COLON: ":"} | {wide: escape(char) for wide, char in zip(_WIDE, _SPECIAL)}
)

TAGS = frozenset(
    "b blockquote br caption center code col colgroup dd div dl dt em font h1 h2 h3 h4 h5 h6 "
    "hr i li ol p pre small span strong sub sup table tbody td tfoot th thead tr tt u ul".split()
)
VOID = frozenset(("br", "col", "hr"))
ATTRIBUTES = frozenset(
    "align bgcolor border cellpadding cellspacing class color colspan dir face height id lang "
    "nowrap rowspan size style valign width".split()
)
# Elements whose content must go as well as the tag.
DROP_CONTENT = frozenset(("script", "title", "noscript", "iframe", "object", "template", "svg", "math"))
_CSS_LOADS = re.compile(r"url\s*\(|image-set\s*\(|@import|expression\s*\(|\\|<", re.I)

CSP = "default-src 'none'; style-src 'unsafe-inline'"

STYLE = """
html, body { height: auto; margin: 0; }
body { padding: 16px; color: #1a1a1a; background: #fff;
       font-family: system-ui, "Segoe UI", "Noto Sans", Arial, sans-serif; font-size: 10pt; }
h3 { font-size: 15pt; margin: 0 0 12px; }
table { border-collapse: collapse; }
td, th { padding: 3px 8px; }
.note { padding: 8px 12px; border: 1px solid #b7791f; background: #fffaf0; max-width: 45em; }
.day { white-space: nowrap; border: 0 !important; padding: 0 !important; }
.number-cell, .total-number-cell { font-variant-numeric: tabular-nums; }
@media print {
  body { padding: 0; font-family: Arial, "Liberation Sans", Helvetica, "Noto Sans", sans-serif; }
  table, td, th, .number-cell, .text-cell { font-size: inherit !important; }
  td, th { padding: 2pt 3pt; }
  thead { display: table-header-group; }
  tr { break-inside: avoid; }
  h1, h2, h3 { break-after: avoid; }
}
"""


# Paper is measured in points, for whichever of Letter and A4 is smaller.
_PORTRAIT, _LANDSCAPE = 510, 720  # between the margins
_CHARACTER = 0.57  # width of a digit in Arial, regular or bold, for a font size of 1
_PADDING = 7  # points beside the text of each column
_WRAP = 16  # characters; longer text can go on several lines
_UNBROKEN = 30  # characters; longer words may be broken anywhere
_DAY = re.compile(r"(\d{4}-\d\d-\d\d)")


def _length(text):
    """Characters, with the narrow ones counted as half."""
    return len(text) - sum(map(text.count, ",.:;'| ")) / 2


def _print_style(characters, columns):
    """Choose the paper and the text size, so that no column falls off the right side."""
    padding = columns * _PADDING
    if characters * _CHARACTER * 9 + padding <= _PORTRAIT:
        page, size = "size: portrait; margin: 15mm", 9
    else:
        page, size = "size: landscape; margin: 10mm", (_LANDSCAPE - padding) / (characters * _CHARACTER)
        size = min(size, 9)
        if size < 5:
            # Too small to read. Use a larger sheet of the same shape; a printer scales it down.
            size = 5
            width = characters * _CHARACTER * size + padding + 60
            page = f"size: {width:.0f}pt {width * 8.5 / 11:.0f}pt; margin: 10mm"
    return f"@media print {{ @page {{ {page}; }} body {{ font-size: {size:.1f}pt; }} }}\n"


def encode(text):
    return text.translate(_ENCODE)


def encode_name(text):
    """For an account's name, where a ":" must not look like the one between two accounts."""
    return encode(text).replace(":", _COLON)


def _breaks(text):
    """Escape text, keep each date on one line and let very long words break."""
    if len(text) > _UNBROKEN:
        text = re.sub(rf"(\S{{{_UNBROKEN}}})(?=\S)", "\\1\0", text)
    text = escape(text, quote=False).replace("\0", "<wbr>")
    return _DAY.sub(r'<span class="day">\1</span>', text)


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out = []
        self.css = []
        self._skipping = None
        self._depth = 0
        self._in_style = False
        self._tables = []  # open tables, the innermost last
        self.widest = (0, 0)  # characters and columns of the widest table

    # Measuring. A table's width is the sum of its columns; a column is as wide as its widest cell.

    def _measure_start(self, tag, attrs):
        if tag == "table":
            self._tables.append({"columns": {}, "spans": [], "next": 0, "cell": None})
        elif not self._tables:
            return
        elif tag == "tr":
            self._tables[-1]["next"] = 0
        elif tag in ("td", "th"):
            span = dict(attrs).get("colspan") or "1"
            self._tables[-1]["cell"] = [int(span) if span.isdecimal() else 1, "", 0]
        elif tag in ("br", "p", "div"):
            self._measure_text("\n")

    def _measure_text(self, text):
        if self._tables and self._tables[-1]["cell"]:
            self._tables[-1]["cell"][1] += text

    def _measure_end(self, tag):
        if not self._tables:
            return
        table = self._tables[-1]
        if tag in ("td", "th") and table["cell"]:
            span, text, inner = table["cell"]
            words = max(map(_length, text.split()), default=0)
            lines = max((_length(line.strip()) for line in text.split("\n")), default=0)
            width = max(inner, min(words, _UNBROKEN), min(lines, _WRAP))
            if span == 1:
                table["columns"][table["next"]] = max(width, table["columns"].get(table["next"], 0))
            else:
                table["spans"].append((range(table["next"], table["next"] + span), width))
            table["next"] += span
            table["cell"] = None
        elif tag == "table":
            columns = table["columns"]
            for places, width in table["spans"]:
                missing = width - sum(columns.get(place, 0) for place in places)
                columns[places[-1]] = columns.get(places[-1], 0) + max(missing, 0)
            total = sum(columns.values())
            self.widest = max(self.widest, (total, len(columns)))
            self._tables.pop()
            if self._tables and self._tables[-1]["cell"]:
                cell = self._tables[-1]["cell"]
                cell[2] = max(cell[2], total + len(columns))

    def handle_starttag(self, tag, attrs):
        if self._skipping:
            self._depth += tag == self._skipping
        elif tag in DROP_CONTENT:
            self._skipping, self._depth = tag, 1
        elif tag == "style":
            self._in_style = True
        elif tag in TAGS:
            self._measure_start(tag, attrs)
            kept = "".join(
                f' {name}="{escape(value or "")}"'
                for name, value in attrs
                if name in ATTRIBUTES and not (name == "style" and _CSS_LOADS.search(value or ""))
            )
            self.out.append(f"<{tag}{kept}>")

    def handle_startendtag(self, tag, attrs):
        if tag in VOID:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self._skipping:
            if tag == self._skipping:
                self._depth -= 1
                if not self._depth:
                    self._skipping = None
        elif tag == "style":
            self._in_style = False
        elif tag in TAGS and tag not in VOID:
            self._measure_end(tag)
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._skipping:
            return
        if self._in_style:
            self.css.append(data)
        else:
            self._measure_text(data)
            self.out.append(_breaks(data))

    def handle_entityref(self, name):
        if not self._skipping:
            self._measure_text("\xa0" if name == "nbsp" else "x")
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self._skipping:
            self._measure_text("x")
            self.out.append(f"&#{name};")


def _for_the_web(body):
    """Drop what only makes sense in the desktop program from GnuCash's "nothing found" page.

    These are whole elements. Text from users never contains a tag, so it cannot match.
    """
    body = re.sub(r"<p>Edit report options\s*</p>", "", body)
    body = body.replace(
        "<p>No transactions were found that match the time interval and account selection "
        "specified in the Options panel.</p>",
        "<p>There are no transactions for the dates and accounts you chose.</p>",
    )
    return re.sub(r"(<h3>([^<]*)</h3>\s*)<h3>\2:</h3>", r"\1", body)  # the title again


def _only_headings(body):
    table = body.partition("<table")[1:]
    return bool(table[0]) and not re.sub(r"<th\b.*?</th>|<[^>]*>", "", "".join(table), flags=re.S).strip()


def clean(html, title, note=""):
    """Return a complete, self-contained page with the report in it, and any note above the table."""
    cleaner = _Cleaner()
    cleaner.feed(html)
    cleaner.close()
    # Drop only the rule that would load something, not the whole sheet.
    css = "".join(
        rule for rule in re.split(r"(?<=[};])", "".join(cleaner.css)) if not _CSS_LOADS.search(rule)
    )
    body = _for_the_web("".join(cleaner.out))
    if not note and _only_headings(body):
        note = "There is nothing to show for the dates and accounts you chose."
    if note:
        before, table, after = body.partition("<table")
        body = f'{before}<p class="note">{escape(note)}</p>{table}{after}'
    page = (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        f"<title>{escape(title)}</title><style>{css}{STYLE}{_print_style(*cleaner.widest)}</style></head>"
        f"<body>{body}</body></html>\n"
    )
    return page.translate(_DECODE)
