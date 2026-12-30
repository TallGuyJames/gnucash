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
.number-cell, .total-number-cell { font-variant-numeric: tabular-nums; }
@media print {
  @page { margin: 15mm; }
  body { padding: 0; font-size: 9pt; }
  thead { display: table-header-group; }
  tr { break-inside: avoid; }
  h1, h2, h3 { break-after: avoid; }
}
"""


def encode(text):
    return text.translate(_ENCODE)


def encode_name(text):
    """For an account's name, where a ":" must not look like the one between two accounts."""
    return encode(text).replace(":", _COLON)


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out = []
        self.css = []
        self._skipping = None
        self._depth = 0
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        if self._skipping:
            self._depth += tag == self._skipping
        elif tag in DROP_CONTENT:
            self._skipping, self._depth = tag, 1
        elif tag == "style":
            self._in_style = True
        elif tag in TAGS:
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
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._skipping:
            return
        if self._in_style:
            self.css.append(data)
        else:
            self.out.append(escape(data, quote=False))

    def handle_entityref(self, name):
        if not self._skipping:
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self._skipping:
            self.out.append(f"&#{name};")


def clean(html, title):
    """Return a complete, self-contained page with the report in it."""
    cleaner = _Cleaner()
    cleaner.feed(html)
    cleaner.close()
    # Drop only the rule that would load something, not the whole sheet.
    css = "".join(
        rule for rule in re.split(r"(?<=[};])", "".join(cleaner.css)) if not _CSS_LOADS.search(rule)
    )
    page = (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        f"<title>{escape(title)}</title><style>{css}{STYLE}</style></head>"
        f"<body>{''.join(cleaner.out)}</body></html>\n"
    )
    return page.translate(_DECODE)
