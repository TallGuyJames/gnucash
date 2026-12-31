"""The printed invoice, bill, credit note or quote, as one HTML page for `pdf.to_pdf`.

Every figure is the engine's own text. Nothing is added up here. All text is escaped.
"""

from datetime import date
from html import escape

from .pdf import LOGO

SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}
LETTER_PAPER = {"USD", "CAD", "MXN"}

# Fixed columns keep amounts on the paper whatever the text, and keep the time down: fitting
# columns to one endless word takes minutes.
STYLE = """
@page { margin: 16mm 17mm 18mm;
  @bottom-left { content: string(name); font: 8pt "Liberation Sans", sans-serif; color: #666 }
  @bottom-right { content: "Page " counter(page) " of " counter(pages);
                  font: 8pt "Liberation Sans", sans-serif; color: #666 } }
body { font: 9.5pt/1.45 "Liberation Sans", sans-serif; color: #1d1d1f; margin: 0 }
h1 { font-size: 22pt; font-weight: normal; line-height: 1.1; margin: 0 0 3mm; string-set: name attr(title) }
h2 { font-size: 8.5pt; color: #5a5a60; margin: 0 0 1mm }
p { margin: 0; white-space: pre-line; overflow-wrap: anywhere }
table { border-collapse: collapse; table-layout: fixed }
th { font-size: 8.5pt; color: #5a5a60; text-align: left }
.sides { width: 100%; margin-bottom: 9mm }
.sides td { vertical-align: top; padding: 0 }
.sides td + td { padding-left: 10mm }
.logo { max-width: 65mm; max-height: 24mm; margin-bottom: 3mm; display: block }
.name { font-size: 12pt; font-weight: bold }
.facts { width: 100% }
.facts th { width: 26mm }
.facts th, .facts td { padding: 0.6mm 0; overflow-wrap: anywhere }
.facts td { text-align: right; padding-left: 4mm }
.due { border-top: 0.6mm solid #1d1d1f; border-bottom: 0.2mm solid #c9c9cf; padding: 2.5mm 0; display: block }
.due b { font-size: 17pt; line-height: 1.2; display: block }
.lines { width: 100%; margin-bottom: 5mm }
.lines th { border-bottom: 0.3mm solid #1d1d1f; padding: 0 0 1.5mm 4mm; vertical-align: bottom }
.lines td { border-bottom: 0.2mm solid #dcdce0; padding: 1.6mm 0 1.6mm 4mm; vertical-align: top }
.lines .day { width: 22mm }
.lines .qty, .lines .off { width: 18mm }
.lines .price { width: 25mm }
.lines .amount { width: 30mm }
.lines tr > :first-child { padding-left: 0; overflow-wrap: anywhere }
.lines tr { break-inside: avoid }
.lines small { display: block; font-size: 8pt; color: #5a5a60 }
.lines .n, .sums .n { text-align: right; overflow-wrap: anywhere }
.sums { margin-left: auto; width: 104mm; break-inside: avoid-page }
.sums .n { width: 42mm }
.sums td { padding: 1mm 0 1mm 6mm; overflow-wrap: anywhere }
.sums td:first-child { padding-left: 0 }
.sums .total td { border-top: 0.3mm solid #1d1d1f; font-weight: bold }
.sums .left td { border-top: 0.6mm solid #1d1d1f; font-weight: bold; font-size: 12.5pt; padding-top: 2mm }
.note { margin-top: 9mm; break-inside: avoid-page }
.intro { margin-bottom: 7mm; orphans: 3; widows: 3 }
.sign { width: 100%; margin-top: 11mm; break-inside: avoid-page }
.sign td { padding: 0 8mm 0 0 }
.sign td + td { width: 45mm; padding: 0 }
.sign div { border-top: 0.3mm solid #1d1d1f; margin-top: 17mm; padding-top: 1mm; color: #5a5a60 }
"""


def _day(text: str | None) -> str:
    if not text:
        return ""
    day = date.fromisoformat(text)
    return f"{day:%b} {day.day}, {day.year}"


def _number(text: str) -> str:
    """1234.50 as 1,234.50. A fraction such as 1/3 is left alone."""
    sign, digits = ("−", text[1:]) if text.startswith("-") else ("", text)
    whole, dot, rest = digits.partition(".")
    return f"{sign}{int(whole):,}{dot}{rest}" if whole.isdigit() else text


def _money(text: str, currency: str, minus: bool = False) -> str:
    if minus and text.strip("0."):
        text = text[1:] if text.startswith("-") else f"-{text}"
    shown = _number(text)
    sign, shown = ("−", shown[1:]) if shown.startswith("−") else ("", shown)
    return f"{sign}{SYMBOLS.get(currency) or currency + chr(0xA0)}{shown}"


def _rows(rows) -> str:
    return "".join(f"<tr><th>{escape(k)}</th><td>{escape(v)}</td></tr>" for k, v in rows if v)


def _address(who: dict, name: str) -> str:
    address = who["address"]
    lines = [address["name"] if address["name"] != name else "", *(address[f"line{n}"] for n in range(1, 5)),
             address["phone"], address["email"]]  # fmt: skip
    return f'<p class="name">{escape(name)}</p><p>{escape(chr(10).join(filter(None, lines)))}</p>'


def _company(company: dict, logo: bool) -> str:
    lines = [company["address"], company["phone"], company["email"], company["website"],
             company["tax_id"] and f"Tax ID: {company['tax_id']}"]  # fmt: skip
    picture = f'<img class="logo" src="{LOGO}" alt="">' if logo else ""
    name = f'<p class="name">{escape(company["name"])}</p>' if company["name"] else ""
    return f"{picture}{name}<p>{escape(chr(10).join(filter(None, lines)))}</p>"


def _lines(document: dict) -> str:
    lines, currency = document["lines"], document["currency"]
    # Columns that would say the same on every line are left out.
    dated = len({line["date"] for line in lines}) > 1
    discounts = any(line.get("discount", "0").strip("0.") for line in lines)
    some_untaxed = 0 < sum(line["taxable"] for line in lines) < len(lines)
    head = ["<th>Description</th>", '<th class="day">Date</th>' if dated else "", '<th class="n qty">Quantity</th>',
            '<th class="n price">Unit price</th>', '<th class="n off">Discount</th>' if discounts else "",
            '<th class="n amount">Amount</th>']  # fmt: skip
    rows = []
    for line in lines:
        text = line["description"] or line["action"]
        small = [line["action"] if line["description"] else "",
                 "Not taxed" if some_untaxed and not line["taxable"] else "",
                 "Unit price includes tax" if line["taxable"] and line["tax_included"] else ""]  # fmt: skip
        small = "".join(f"<small>{escape(part)}</small>" for part in small if part)
        off = line.get("discount", "0")
        if not off.strip("0."):
            off = ""
        else:
            off = f"{_number(off)}%" if line["discount_type"] == "percent" else _money(off, currency)
        cells = [f"<td>{escape(text)}{small}</td>", f'<td class="day">{_day(line["date"])}</td>' if dated else "",
                 f'<td class="n">{_number(line["quantity"])}</td>',
                 f'<td class="n">{escape(_money(line["price"], currency))}</td>',
                 f'<td class="n">{escape(off)}</td>' if discounts else "",
                 f'<td class="n">{escape(_money(line["subtotal"], currency))}</td>']  # fmt: skip
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return f'<table class="lines"><thead><tr>{"".join(head)}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def _sums(document: dict, left: str) -> str:
    currency = document["currency"]
    rows = [("", "Subtotal", _money(document["subtotal"], currency))]
    rows += [("", tax["account_name"] or "Tax", _money(tax["amount"], currency)) for tax in document["taxes"]]
    rows.append(("total", "Total", _money(document["total"], currency)))
    for item in document["applied"]:
        credit = document["credit_note"]
        if item["kind"] == "payment":
            what = "Refund" if credit else "Payment"
        else:
            labels = ", ".join(other["label"] for other in item["documents"])
            what = f"Used on {labels}" if credit else labels or "Credit"
        number = f" ({item['number']})" if item["kind"] == "payment" and item["number"] else ""
        rows.append(("", f"{what}{number}, {_day(item['date'])}", _money(item["amount"], currency, minus=True)))
    if document["status"] != "draft" and document["kind"] != "quote":
        rows.append(("left", left, _money(document["balance"], currency)))
    return '<table class="sums">' + "".join(
        f'<tr class="{kind}"><td>{escape(label)}</td><td class="n">{escape(amount)}</td></tr>'
        for kind, label, amount in rows
    ) + "</table>"  # fmt: skip


def page(data: dict, logo: bool = False) -> str:
    """`data` comes from the `print_data` operation."""
    document, owner, company = data["document"], data["owner"], data["company"]
    bill, credit, draft = document["kind"] == "bill", document["credit_note"], document["status"] == "draft"
    quote = document["kind"] == "quote"
    kind = "Credit note" if credit else document["kind"].capitalize()
    left = "Credit left" if credit else "Amount due"
    title = f"{kind} {document['number']}"
    if quote:  # Only somebody who pays needs the tax ID.
        company = company | {"tax_id": ""}
    them, us = _address(owner, owner["name"]), _company(company, logo)
    if bill:  # We received it, so the vendor is the sender.
        sender, receiver = them, _company(company, False)
    else:
        sender, receiver = us, them
    issued = document["date_posted"] or document["date_opened"]
    facts = _rows([
        ("Number", document["number"]), ("Date", _day(issued)),
        ("Due date", "" if credit else _day(document["due_date"])),
        ("Valid until", _day(document.get("valid_until"))),
        ("Terms", "" if credit else data["terms"]), ("Reference", document["reference"]),
    ])  # fmt: skip
    if quote:
        until = document["valid_until"]
        box = (f'<div class="due">Total<b>{escape(_money(document["total"], document["currency"]))}</b>'
               f"{f'Valid until {_day(until)}' if until else ''}</div>")  # fmt: skip
    elif draft:
        box = '<div class="due">Draft<b>Not issued yet</b></div>'
    else:
        paid = not document["balance"].strip("0.")
        after = "" if credit or paid else f"Due {_day(document['due_date'])}"
        box = (f'<div class="due">{left}<b>{escape(_money(document["balance"], document["currency"]))}</b>'
               f"{after or ('Paid in full' if paid and not credit else '')}</div>")  # fmt: skip
    note = f'<div class="note"><h2>Notes</h2><p>{escape(document["printed_note"])}</p></div>'
    intro = f'<p class="intro">{escape(document["intro"])}</p>' if quote and document["intro"] else ""
    sign = (
        '<table class="sign"><tr><td colspan="2">Signing below accepts the work, prices and terms in this quote.</td></tr>'
        "<tr><td><div>Name and signature</div></td><td><div>Date</div></td></tr></table>"
    ) if quote else ""  # fmt: skip
    whom = "Prepared for" if quote else "Credit to" if credit and not bill else "Bill to"
    paper = "letter" if document["currency"] in LETTER_PAPER else "A4"
    return (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
        f"<style>@page {{ size: {paper} }}{STYLE}</style></head><body>"
        f'<table class="sides"><tr><td>{sender}</td><td><h1 title="{escape(title)}">{kind}</h1>'
        f'<table class="facts">{facts}</table></td></tr></table>'
        f'<table class="sides"><tr><td><h2>{whom}</h2>{receiver}</td>'
        f"<td>{box}</td></tr></table>"
        f"{intro}{_lines(document)}{_sums(document, left)}{note if document['printed_note'] else ''}{sign}</body></html>"
    )
