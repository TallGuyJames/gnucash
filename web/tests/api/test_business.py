"""Customers, invoices, bills and payments through the API, with the real engine."""

import asyncio
import io
import os
import random
import re
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import zlib
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from web.api import pdf as api_pdf
from web.api import reports as api_reports
from web.api.app import create_app
from web.api.errors import ApiError

from .conftest import ADMIN, ORIGIN, PEOPLE, headers, wait_until
from .test_engine_e2e import call, real  # noqa: F401  (fixtures)
from .test_reports import needs_reports

V1 = "/api/v1"


@pytest.fixture
def shop(call):  # noqa: F811
    """`shop(method, path, body, role=, expect=)`, with a few accounts and one customer."""
    for role in ("viewer", "editor"):
        call.app.state.db.add_user(ADMIN, PEOPLE[role], role)

    def shop(method, path, body=None, *, role="editor", expect=None):
        response = call.client.request(method, V1 + path, json=body, headers=headers(role))
        wanted = expect or (201 if method == "POST" and path.count("/") == 1 else 200)
        assert response.status_code == wanted, response.text
        return response.json()

    shop.app, shop.client = call.app, call.client
    shop.id = {
        name: shop("POST", "/accounts", {"name": name, "type": kind})["id"]
        for name, kind in (("Bank", "BANK"), ("Receivable", "RECEIVABLE"), ("Payable", "PAYABLE"),
                           ("Sales", "INCOME"), ("Rent", "EXPENSE"), ("Tax", "LIABILITY"))
    }  # fmt: skip
    entries = [{"account_id": shop.id["Tax"], "amount": "8.25"}]
    shop.table = shop("POST", "/tax_tables", {"name": "Sales tax", "entries": entries})
    shop.terms = shop("POST", "/terms", {"name": "Net 30", "due_days": 30})
    shop.customer = shop("POST", "/customers", {
        "name": "Synthetic Customer", "address": {"line1": "1 Example Road"},
        "terms_id": shop.terms["id"], "tax_table_id": shop.table["id"]})  # fmt: skip
    return shop


def draft(shop, **extra):
    line = {"account_id": shop.id["Sales"], "description": "Widgets", "quantity": "3", "price": "33.33",
            "discount": "10"}  # fmt: skip
    return {"owner_id": shop.customer["id"], "date_opened": "2026-01-05", "lines": [line], **extra}


def test_invoice_from_draft_to_paid(shop):
    made = shop("POST", "/invoices", draft(shop, request_id="invoice-0001"))
    assert (made["subtotal"], made["tax"], made["total"], made["status"]) == ("89.99", "7.42", "97.41", "draft")
    assert shop("POST", "/invoices", draft(shop, request_id="invoice-0001")) == made
    shop("POST", "/invoices", draft(shop, request_id="invoice-0001", notes="x"), expect=409)
    path = f"/invoices/{made['id']}"
    # What was read can be sent back, calculated fields included.
    changed = shop("PATCH", path, {"version": made["version"], "lines": made["lines"], "notes": "Thanks"})
    assert (changed["total"], changed["notes"]) == ("97.41", "Thanks")
    shop("PATCH", path, {"version": made["version"], "notes": "late"}, expect=409)
    posted = shop("POST", f"{path}/post", {"version": changed["version"], "date": "2026-01-06"})
    assert (posted["due_date"], posted["status"]) == ("2026-02-05", "overdue")
    assert shop("GET", f"/terms/{shop.terms['id']}/due_date?date=2026-01-06") == {"due_date": "2026-02-05"}
    shop("PATCH", path, {"version": posted["version"], "notes": "x"}, expect=409)
    shop("DELETE", f"{path}?version={posted['version']}", expect=409)

    pay = {"request_id": "payment-0001", "owner_id": shop.customer["id"], "date": "2026-02-01", "amount": "100.00",
           "account_id": shop.id["Bank"], "documents": [{"id": made["id"]}]}  # fmt: skip
    payment = shop("POST", "/payments", pay)
    assert payment["unused"] == "2.59" and shop("POST", "/payments", pay) == payment
    assert shop("GET", path)["status"] == "paid"
    assert [d["id"] for d in shop("GET", "/invoices?status=paid")["items"]] == [made["id"]]
    assert shop("GET", "/invoices?status=draft")["items"] == []
    error = shop("POST", f"{path}/unpost", {"version": posted["version"]}, expect=409)["error"]
    assert "Undo them first" in error["message"]

    owner = f"/customers/{shop.customer['id']}"
    assert shop("GET", f"{owner}/open_items")["owner"]["unused_credit"] == "2.59"
    assert [r["kind"] for r in shop("GET", f"{owner}/activity")["items"]] == ["payment", "invoice"]
    assert shop("GET", f"{owner}/direct") == {"items": [], "next_cursor": None, "years": []}
    aging = shop("GET", "/customers/aging?date=2026-03-01")["currencies"][0]
    assert aging["totals"]["total"] == "-2.59"

    now = shop("POST", f"/payments/{payment['id']}/unapply",
               {"version": payment["version"], "document_id": made["id"]}, expect=200)  # fmt: skip
    assert now["unused"] == "100.00"
    assert shop("POST", f"{path}/apply_credit", {})["status"] == "paid"
    now = shop("GET", f"/payments/{payment['id']}")
    shop("DELETE", f"/payments/{payment['id']}?version={now['version']}")
    back = shop("POST", f"{path}/unpost", {"version": posted["version"]})
    shop("DELETE", f"{path}?version={back['version']}")
    shop("GET", path, expect=404)

    rows = shop("GET", "/audit?limit=100", role="admin")["items"]
    done = [row["op"] for row in rows if row["op"].startswith(("invoices", "payments"))]
    assert done == ["invoices.delete", "invoices.unpost", "payments.delete", "invoices.apply_credit",
                    "payments.unapply", "payments.create", "invoices.post", "invoices.update",
                    "invoices.create"]  # fmt: skip
    post = next(row for row in rows if row["op"] == "invoices.post")
    assert (post["before"], post["after"], post["email"]) == (changed, posted, PEOPLE["editor"])


def test_bill_credit_note_and_copy(shop):
    vendor = shop("POST", "/vendors", {"name": "Synthetic Vendor"})
    lines = [{"account_id": shop.id["Rent"], "price": "80.00"}]
    bill = shop("POST", "/bills", {"owner_id": vendor["id"], "date_opened": "2026-01-05", "lines": lines})
    bill = shop("POST", f"/bills/{bill['id']}/post", {"version": bill["version"], "date": "2026-01-05"})
    note = shop("POST", f"/bills/{bill['id']}/duplicate", {"credit_note": True}, expect=201)
    row = shop("GET", "/audit?op=bills.duplicate", role="admin")["items"][0]
    assert row["object_id"] == note["id"] != bill["id"]  # the copy is what was made
    shop("POST", f"/bills/{note['id']}/post", {"version": note["version"], "date": "2026-01-06"})
    assert shop("POST", f"/bills/{bill['id']}/apply_credit", {"credit_ids": [note["id"]]})["status"] == "paid"
    assert shop("GET", f"/vendors/{vendor['id']}")["balance"] == "0.00"
    shop("GET", f"/invoices/{bill['id']}", expect=404)
    shop("POST", "/bills", {"owner_id": vendor["id"], "lines": [{**lines[0], "discount": "5"}]}, expect=422)


def test_owner_terms_and_tax_changes(shop):
    path = f"/customers/{shop.customer['id']}"
    changed = shop("PATCH", path, {"version": shop.customer["version"], "address": {"phone": "555 0100"},
                                   "terms_id": None, "active": False})  # fmt: skip
    assert changed["address"]["line1"] == "1 Example Road" and changed["address"]["phone"] == "555 0100"
    assert changed["terms_id"] is None and changed["tax_table_id"] == shop.table["id"]
    assert shop("GET", "/customers?active=true")["items"] == []
    path = f"/tax_tables/{shop.table['id']}"
    table = shop("GET", path)
    entries = [table["entries"][0] | {"amount": "9"}]
    assert shop("PATCH", path, {"version": table["version"], "entries": entries})["entries"][0]["amount"] == "9"
    path = f"/terms/{shop.terms['id']}"
    terms = shop("GET", path)
    assert shop("PATCH", path, {"version": terms["version"], "due_days": 45})["due_days"] == 45
    assert len(shop("GET", "/terms")["items"]) == len(shop("GET", "/tax_tables")["items"]) == 1


def test_dashboard(shop):
    made = shop("POST", "/invoices", draft(shop))
    posted = shop("POST", f"/invoices/{made['id']}/post", {"version": made["version"], "date": "2026-01-06"})
    found = shop("GET", "/dashboard", role="viewer")
    assert (found["currency"], found["cash"], found["payables"]) == ("USD", "0.00", "0.00")
    assert found["receivables"] == found["receivables_overdue"] == "97.41"
    assert [t["id"] for t in found["recent"]] == [posted["transaction_id"]]


def test_bad_requests(shop):
    for body in (draft(shop, total="5.00"), draft(shop, owner_id="x"), draft(shop, date_opened="2026-02-30"),
                 draft(shop, lines=[{"account_id": shop.id["Sales"], "price": 5}]), {}):  # fmt: skip
        shop("POST", "/invoices", body, expect=422)
    error = shop("POST", "/invoices", draft(shop, lines=[{"account_id": shop.id["Bank"], "price": "1.2345678"}]),
                 expect=422)["error"]  # fmt: skip
    assert error["field"] == "lines.0.price"
    assert shop("GET", "/invoices")["items"] == []


def test_roles(shop):
    """A viewer reads everything here and changes nothing."""
    made = shop("POST", "/invoices", draft(shop))
    posted = shop("POST", f"/invoices/{made['id']}/post", {"version": made["version"], "date": "2026-01-05"})
    owner, id = shop.customer["id"], posted["id"]
    for path in ("/dashboard", "/customers", "/vendors", "/terms", "/tax_tables", "/invoices", "/bills", "/payments",
                 "/customers/aging", "/vendors/aging", f"/customers/{owner}", f"/customers/{owner}/open_items",
                 f"/customers/{owner}/activity", f"/invoices/{id}"):  # fmt: skip
        shop("GET", path, role="viewer")
    before = shop("GET", "/audit?limit=100", role="admin")["items"]
    writes = [("POST", f"/{group}") for group in
              ("customers", "vendors", "terms", "tax_tables", "invoices", "bills", "payments")]  # fmt: skip
    writes += [("PATCH", f"/{group}/{id}") for group in
               ("customers", "vendors", "terms", "tax_tables", "invoices", "bills")]  # fmt: skip
    writes += [("DELETE", f"/{group}/{id}?version=x") for group in ("invoices", "bills", "payments")]
    writes += [("POST", f"/{group}/{id}/{verb}") for group in ("invoices", "bills")
               for verb in ("post", "unpost", "duplicate", "apply_credit")]  # fmt: skip
    writes += [("POST", f"/payments/{id}/unapply")]
    for method, path in writes:
        shop(method, path, {}, role="viewer", expect=403)
    assert shop("GET", "/audit?limit=100", role="admin")["items"] == before


# The PDF


def pdf_text(content, tmp_path):
    file = tmp_path / "out.pdf"
    file.write_bytes(content)
    return subprocess.run(["pdftotext", "-layout", file, "-"], check=True, capture_output=True, text=True).stdout


def picture(kind="PNG", size=(300, 100), mode="RGB", **extra):
    out = io.BytesIO()
    Image.new(mode, size, "red" if mode != "CMYK" else 0).save(out, kind, **extra)
    return out.getvalue()


def send_logo(shop, data, role="admin", kind="application/octet-stream"):
    return shop.client.put(f"{V1}/settings/logo", content=data, headers=headers(role, **{"Content-Type": kind}))


def part_paid(shop, **extra):
    made = shop("POST", "/invoices", draft(shop, **extra))
    posted = shop("POST", f"/invoices/{made['id']}/post", {"version": made["version"], "date": "2026-01-06"})
    shop("POST", "/payments", {"owner_id": shop.customer["id"], "date": "2026-02-01", "amount": "40.00",
                               "account_id": shop.id["Bank"], "documents": [{"id": made["id"]}]})  # fmt: skip
    return posted


def set_company(shop):
    settings = shop("GET", "/settings")
    company = {"name": "Example <b>& Sons</b>", "address": "9 Sample Street\nExampletown", "tax_id": "00-0000000"}
    shop("PATCH", "/settings", {"version": settings["version"], "company": company}, role="admin")


def test_invoice_pdf(shop, tmp_path):
    set_company(shop)
    made = part_paid(shop, number="A/1 é\"x", notes="PRIVATE REMARK", printed_note="Pay <i>Example Bank</i>")
    response = shop.client.get(f"{V1}/invoices/{made['id']}.pdf", headers=headers("viewer"))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="invoice-A1x.pdf"'
    text = pdf_text(response.content, tmp_path)
    for wanted in ("Example <b>& Sons</b>", "9 Sample Street", "Tax ID: 00-0000000", "Synthetic Customer",
                   "1 Example Road", "Widgets", "$33.33", "10%", "$89.99", "$7.42", "$97.41", "Feb 5, 2026",
                   "\u2212$40.00", "Amount due", "$57.41", "Pay <i>Example Bank</i>", "Page 1 of 1"):  # fmt: skip
        assert wanted in text, text
    assert "PRIVATE" not in text
    assert shop.client.get(f"{V1}/invoices/{'0' * 32}.pdf", headers=headers()).status_code == 404
    assert shop.client.get(f"{V1}/invoices/{made['id']}.pdf").status_code == 401


def test_private_notes_are_never_printed(shop, tmp_path):
    vendor = shop("POST", "/vendors", {"name": "Synthetic Vendor", "notes": "PRIVATE"})
    now = shop("GET", "/customers/" + shop.customer["id"])
    shop("PATCH", "/customers/" + now["id"], {"version": now["version"], "notes": "PRIVATE"})
    for group, owner, account, credit in (("invoices", now, "Sales", False), ("invoices", now, "Sales", True),
                                          ("bills", vendor, "Rent", False)):  # fmt: skip
        line = {"account_id": shop.id[account], "description": "Shown", "price": "5.00", "notes": "PRIVATE"}
        made = shop("POST", f"/{group}", {"owner_id": owner["id"], "credit_note": credit, "notes": "PRIVATE",
                                          "printed_note": "Printed text", "lines": [line | {"taxable": False}]})  # fmt: skip
        for step in ("draft", "posted"):
            pdf = shop.client.get(f"{V1}/{group}/{made['id']}.pdf", headers=headers()).content
            (tmp_path / "raw.pdf").write_bytes(pdf)
            details = subprocess.run(["pdfinfo", tmp_path / "raw.pdf"], check=True, capture_output=True, text=True)
            text = pdf_text(pdf, tmp_path)
            assert "Printed text" in text and "Shown" in text, step
            assert "PRIVATE" not in text + details.stdout, (group, step)
            if step == "draft":
                shop("POST", f"/{group}/{made['id']}/post", {"version": made["version"], "date": "2026-01-06"})


def test_quotes(shop, tmp_path):
    set_company(shop)
    body = draft(shop, number="1001", intro="Dear <b>Pat</b>\n\nOut of scope: photos", printed_note="Net 15", notes="PRIVATE REMARK",
                 valid_until="2099-01-31", request_id="quote-00001")  # fmt: skip
    made = shop("POST", "/quotes", body, expect=201)
    assert shop("POST", "/quotes", body, expect=201) == made
    shop("POST", "/quotes", body | {"credit_note": True, "request_id": "quote-00002"}, expect=422)
    shop("POST", "/quotes", body, role="viewer", expect=403)
    path = f"/quotes/{made['id']}"
    shop("POST", f"{path}/post", {"version": made["version"], "date": "2026-01-06"}, expect=404)
    shop("GET", f"/invoices/{made['id']}", expect=404)
    shop("GET", "/quotes?status=paid", expect=422)
    pdf = shop.client.get(f"{V1}{path}.pdf", headers=headers("viewer"))
    assert pdf.headers["content-disposition"] == 'inline; filename="quote-1001.pdf"'
    text = pdf_text(pdf.content, tmp_path)
    assert "9 Sample Street" in text and "Tax ID" not in text and "00-0000000" not in text
    text = pdf_text(pdf.content, tmp_path)
    for word in ("Quote", "Prepared for", "Dear <b>Pat</b>", "Out of scope", "Net 15", "Valid until Jan 31, 2099", "signature"):
        assert word in text, word
    for word in ("PRIVATE", "Amount due", "Draft", "Invoice", "Bill to"):
        assert word not in text, word
    changed = shop("PATCH", path, {"version": made["version"], "valid_until": None})
    assert changed["valid_until"] is None and changed["intro"] == made["intro"]
    yes = shop("POST", f"{path}/answer", {"version": changed["version"], "answer": "accepted"})
    invoice = shop("POST", f"{path}/invoice", {"version": yes["version"], "request_id": "quote-00003"}, expect=201)
    assert invoice["kind"] == "invoice" and shop("GET", path)["invoices"][0]["id"] == invoice["id"]
    assert shop("GET", "/quotes?status=accepted")["items"][0]["id"] == made["id"]
    ops = [row["op"] for row in shop("GET", "/audit?op=quotes", role="admin")["items"]]
    assert ops == ["quotes.invoice", "quotes.answer", "quotes.update", "quotes.create"]


def test_default_printed_note(shop):
    now = shop("GET", "/settings")
    change = {"version": now["version"], "default_printed_note": "Pay to Example Bank"}
    shop("PATCH", "/settings", change, role="editor", expect=403)
    assert shop("PATCH", "/settings", change, role="admin")["default_printed_note"] == "Pay to Example Bank"
    assert shop("POST", "/invoices", draft(shop))["printed_note"] == "Pay to Example Bank"
    assert shop("POST", "/invoices", draft(shop, printed_note=""))["printed_note"] == ""


def test_other_pdfs(shop, tmp_path):
    def text(group, id):
        return pdf_text(shop.client.get(f"{V1}/{group}/{id}.pdf", headers=headers()).content, tmp_path)

    made = shop("POST", "/invoices", draft(shop, credit_note=True))
    page = text("invoices", made["id"])
    assert "Credit note" in page and "Not issued yet" in page and "Amount due" not in page
    shop("POST", f"/invoices/{made['id']}/post", {"version": made["version"], "date": "2026-01-06"})
    page = text("invoices", made["id"])
    assert "Credit left" in page and "Due" not in page
    vendor = shop("POST", "/vendors", {"name": "Synthetic Vendor"})
    lines = [{"account_id": shop.id["Rent"], "price": "1234567.80"}]
    bill = shop("POST", "/bills", {"owner_id": vendor["id"], "lines": lines})
    page = text("bills", bill["id"])
    assert "Synthetic Vendor" in page and "$1,234,567.80" in page


def pages(shop, document, tmp_path, kind="invoices"):
    response = shop.client.get(f"{V1}/{kind}/{document['id']}.pdf", headers=headers("viewer"))
    assert response.status_code == 200, response.text
    return pdf_text(response.content, tmp_path).split("\f")[:-1]


def test_invoice_pdf_keeps_amounts_on_the_page(shop, tmp_path):
    """A long word used to push every amount past the edge of the paper."""
    line = {"account_id": shop.id["Sales"], "quantity": "2", "price": "61.73"}
    attack = "</td></table><script>x</script><style>*{display:none}</style>&lt;"
    made = shop("POST", "/invoices", draft(shop, printed_note=f"Pay soon.\n{attack}", reference="R" * 300, lines=[
        line | {"description": "W" * 1900}, line | {"description": "word " * 390},
        line | {"description": attack}]))  # fmt: skip
    text = "\n".join(pages(shop, made, tmp_path))
    assert text.count("$123.46") == 3 and "Pay soon." in text and "<script>" in text
    for wanted in (made["subtotal"], made["tax"], made["total"]):
        assert f"${wanted}" in text, text


@pytest.mark.parametrize("kind, credit_note", [("invoices", False), ("bills", False),
                                               ("invoices", True), ("bills", True)])
def test_draft_changed_after_a_restart_is_saved(shop, book, tmp_path, kind, credit_note):
    """The answer used to show the new amount while the file kept the old one."""
    def restart():
        worker = shop.app.state.worker
        old = worker.process.pid
        os.kill(old, signal.SIGKILL)
        wait_until(lambda: worker.process and worker.process.pid != old and not worker.lock.locked(), 60)

    def in_file():
        side = "i" if kind == "invoices" else "b"
        with closing(sqlite3.connect(f"file:{book.path}?mode=ro", uri=True)) as con:
            lines = con.execute(f"SELECT quantity_num, quantity_denom, {side}_price_num, {side}_price_denom,"
                                " description FROM entries").fetchall()
            rates = con.execute("SELECT amount_num, amount_denom FROM taxtable_entries").fetchall()
        net = sum(abs(Decimal(a) / b * c / d) for a, b, c, d, _ in lines)
        return net, sorted(line[4] for line in lines), {Decimal(a) / b for a, b in rates}

    owner = shop.customer if kind == "invoices" else shop(
        "POST", "/vendors", {"name": "Synthetic Vendor", "tax_table_id": shop.table["id"]})
    account = shop.id["Sales" if kind == "invoices" else "Rent"]
    line = {"account_id": account, "description": "Old", "price": "20.00", "tax_table_id": shop.table["id"]}
    made = shop("POST", f"/{kind}", {"owner_id": owner["id"], "date_opened": "2026-01-05",
                                     "credit_note": credit_note, "lines": [line, line]})  # fmt: skip
    path, table = f"/{kind}/{made['id']}", f"/tax_tables/{shop.table['id']}"
    assert (made["total"], in_file()) == ("43.30", (40, ["Old", "Old"], {Decimal("8.25")}))

    restart()
    lines = [made["lines"][0] | {"description": "New", "price": "50.00", "quantity": "3"}, made["lines"][1]]
    changed = shop("PATCH", path, {"version": made["version"], "lines": lines})
    assert (changed["subtotal"], changed["total"]) == ("170.00", "184.03")  # tax 14.025
    now = shop("GET", table)
    shop("PATCH", table, {"version": now["version"], "entries": [now["entries"][0] | {"amount": "10"}]})
    before = shop("GET", path)
    assert before["total"] == "187.00"

    restart()
    assert shop("GET", path) == before and shop("GET", table)["entries"][0]["amount"] == "10"
    assert in_file() == (170, ["New", "Old"], {Decimal(10)})
    pdf = shop.client.get(f"{V1}{path}.pdf", headers=headers("viewer"))
    assert pdf.status_code == 200 and "$187.00" in pdf_text(pdf.content, tmp_path)


def test_long_invoice_pdf_starts_on_the_first_page(shop, tmp_path):
    lines = [{"account_id": shop.id["Sales"], "price": "1.00", "description": f"Item {n}."} for n in range(60)]
    found = pages(shop, shop("POST", "/invoices", draft(shop, lines=lines)), tmp_path)
    assert "Item 0." in found[0] and "Item 20." in found[0] and f"Page 1 of {len(found)}" in found[0]
    assert len(found) == 3 and "Total" in found[-1]
    for number, page in enumerate(found):
        assert ("Description" in page) == ("Item" in page), number  # the headings are repeated
    assert [int(n) for n in re.findall(r"Item (\d+)\.", "".join(found))] == list(range(60))


@pytest.mark.parametrize("kind", ["invoices", "bills"])
@pytest.mark.parametrize("credit_note", [False, True])
def test_private_notes_never_reach_the_pdf(shop, tmp_path, monkeypatch, kind, credit_note):
    """The printed page is made from this HTML and the logo, and nothing else."""
    sent = []

    async def keep(html, logo=b""):
        sent.append(html)
        return await to_pdf(html, logo)

    to_pdf = api_pdf.to_pdf
    monkeypatch.setattr(api_reports, "to_pdf", keep)
    owners, account = ("customers", "Sales") if kind == "invoices" else ("vendors", "Rent")
    owner = shop("POST", f"/{owners}", {"name": "Someone", "notes": "PRIVATE owner"})
    lines = [{"account_id": shop.id[account], "price": "5.00", "description": "Shown", "notes": "PRIVATE line"}]
    made = shop("POST", f"/{kind}", {"owner_id": owner["id"], "credit_note": credit_note, "lines": lines,
                                     "notes": "PRIVATE remark", "printed_note": "For them"})  # fmt: skip
    path = f"/{kind}/{made['id']}"
    (tmp_path / "x").mkdir()
    for step in ("draft", "posted", "paid"):
        if step == "posted":
            made = shop("POST", f"{path}/post", {"version": made["version"], "date": "2026-01-06",
                                                 "memo": "PRIVATE memo"})  # fmt: skip
        if step == "paid" and not credit_note:
            shop("POST", "/payments", {"owner_id": owner["id"], "date": "2026-01-07", "amount": "2.00",
                                       "account_id": shop.id["Bank"], "documents": [{"id": made["id"]}],
                                       "memo": "PRIVATE payment"})  # fmt: skip
        pdf = shop.client.get(f"{V1}{path}.pdf", headers=headers("viewer")).content
        text = pdf_text(pdf, tmp_path)
        (tmp_path / "x.pdf").write_bytes(pdf)
        about = subprocess.run(["pdfinfo", tmp_path / "x.pdf"], capture_output=True, text=True, check=True).stdout
        files = subprocess.run(["pdfdetach", "-list", tmp_path / "x.pdf"], capture_output=True, text=True).stdout
        assert "For them" in text and "Shown" in text and files.startswith("0 embedded")
        assert "PRIVATE" not in sent[-1] + text + about
    assert len(sent) == 3 and shop("GET", path)["notes"] == "PRIVATE remark"


@needs_reports
def test_no_report_shows_private_notes(shop):
    made = shop("POST", "/invoices", draft(shop, notes="PRIVATE remark"))
    body = {"options": {"invoice": made["id"]}}
    run = shop("POST", "/reports/invoice/run", body, role="viewer", expect=200)
    page = shop.client.get(run["url"], headers=headers("viewer")).text
    assert "Widgets" in page and "PRIVATE" not in page
    body["options"]["show_invoice_notes"] = True
    shop("POST", "/reports/invoice/run", body, role="viewer", expect=422)


def test_pdf_totals_against_an_independent_sum(shop, tmp_path):
    """Worked out here with exact fractions, then compared with each labelled row of the PDF."""
    rng, rates = random.Random(4), {"One": {"Tax": "8.875"}, "Two": {"Tax": "7", "County": "2.375"}}
    shop.id["County"] = shop("POST", "/accounts", {"name": "County", "type": "LIABILITY"})["id"]
    tables = {name: shop("POST", "/tax_tables", {"name": name, "entries": [
        {"account_id": shop.id[to], "amount": rate} for to, rate in parts.items()]})["id"]
        for name, parts in rates.items()}  # fmt: skip
    vendor = shop("POST", "/vendors", {"name": "Synthetic Vendor"})

    def cents(value):
        whole, rest = divmod(abs(value) * 100, 1)
        assert rest != Fraction(1, 2)  # chosen so that the way halves are rounded does not matter
        return Decimal(int(whole) + (rest > Fraction(1, 2))) / 100 * (-1 if value < 0 else 1)

    for number in range(16):
        kind, credit = ("invoices", "bills")[number % 3 == 2], number % 4 == 3
        lines, amounts, taxes = [], [], {"Tax": Fraction(0), "County": Fraction(0)}
        while len(lines) < rng.randint(2, 6):
            name, included, taxable = rng.choice(("One", "Two")), rng.random() < 0.5, rng.random() < 0.8
            quantity, price = rng.choice(("1", "3", "2.25", "0.333", "120")), rng.choice(
                ("9.99", "19.95", "33.33", "1234.56", "47.115"))  # fmt: skip
            off = rng.choice(("0", "2.5", "10")) if kind == "invoices" else "0"
            parts = {to: Fraction(rate) / 100 for to, rate in rates[name].items()} if taxable else {}
            rate = sum(parts.values())
            net = Fraction(quantity) * Fraction(price)
            net = (net / (1 + rate) if included else net) * (1 - Fraction(off) / 100)
            if net * 100 % 1 == Fraction(1, 2):
                continue
            line = {"account_id": shop.id["Sales" if kind == "invoices" else "Rent"], "quantity": quantity,
                    "price": price, "taxable": taxable, "tax_table_id": tables[name], "tax_included": included,
                    "description": f"Line {len(lines)}."}  # fmt: skip
            lines.append(line | ({"discount": off} if kind == "invoices" else {}))
            amounts.append(cents(net))
            for to in parts:
                taxes[to] += net * parts[to]
        total = sum(amounts) + sum(cents(tax) for tax in taxes.values())
        made = shop("POST", f"/{kind}", {"owner_id": shop.customer["id"] if kind == "invoices" else vendor["id"],
                                         "credit_note": credit, "lines": lines})  # fmt: skip
        drawn = " ".join(pages(shop, made, tmp_path, kind))
        assert row(drawn, "Total") == total  # known before it is posted
        shop("POST", f"/{kind}/{made['id']}/post", {"version": made["version"], "date": "2026-03-31"})
        drawn = " ".join(pages(shop, made, tmp_path, kind))
        assert [row(drawn, f"Line {n}.") for n in range(len(lines))] == amounts
        assert row(drawn, "Subtotal") == sum(amounts) and row(drawn, "Total") == total
        for to, tax in taxes.items():  # each tax in a row of its own
            assert row(drawn, to) == (cents(tax) if tax else None)
        assert row(drawn, "Credit left" if credit else "Amount due", last=True) == total
        if credit or total < 10:
            continue
        owner = {"owner_id": shop.customer["id"] if kind == "invoices" else vendor["id"]}
        shop("POST", "/payments", owner | {"date": "2026-04-01", "amount": "3.21", "account_id": shop.id["Bank"],
                                           "documents": [{"id": made["id"]}]})  # fmt: skip
        note = shop("POST", f"/{kind}", owner | {"credit_note": True, "lines": [
            {"account_id": lines[0]["account_id"], "price": "4.56", "taxable": False}]})  # fmt: skip
        shop("POST", f"/{kind}/{note['id']}/post", {"version": note["version"], "date": "2026-04-02"})
        shop("POST", f"/{kind}/{made['id']}/apply_credit", {"credit_ids": [note["id"]]})
        drawn = " ".join(pages(shop, made, tmp_path, kind))
        assert (row(drawn, "Payment"), row(drawn, "Credit note")) == (Decimal("3.21"), Decimal("4.56"))
        assert (row(drawn, "Total"), row(drawn, "Amount due", last=True)) == (total, total - Decimal("7.77"))
        drawn = " ".join(pages(shop, note, tmp_path, kind))
        assert (row(drawn, "Used on"), row(drawn, "Credit left", last=True)) == (Decimal("4.56"), 0)


def row(text, label, last=False):
    """The last amount on the line of text that starts with the label."""
    found = [line for line in text.splitlines() if line.strip().startswith(label)]
    if not found:
        return None
    return Decimal(re.findall(r"\$([0-9,]+\.[0-9]{2})", found[-1 if last else 0])[-1].replace(",", ""))


def test_logo_and_notes_survive_a_backup_and_restore(shop, real, cloudflare, tmp_path):
    """Copied while the server runs, then opened by another server."""
    assert send_logo(shop, picture(size=(640, 200))).status_code == 200
    made = part_paid(shop, notes="PRIVATE", printed_note="Pay to Example Bank")
    path = f"{V1}/invoices/{made['id']}"

    def seen(client):
        pdf = client.get(f"{path}.pdf", headers=headers()).content
        logo = client.get(f"{V1}/settings/logo", headers=headers()).content
        return pdf_text(pdf, tmp_path), b"/Image" in pdf, logo, client.get(path, headers=headers()).json()

    before = seen(shop.client)
    copies = tmp_path / "copies"
    env = {**os.environ, "GNCWEB_BOOK": str(real.book), "GNCWEB_DATA": str(real.data), "GNCWEB_BACKUPS": str(copies)}
    subprocess.run([Path(__file__).parents[2] / "deploy" / "backup.sh"], env=env, check=True, capture_output=True)
    send_logo(shop, picture(size=(10, 10)))  # after the backup, so it must not come back
    (saved,) = copies.glob("*Z")
    other = tmp_path / "other"
    (other / "data").mkdir(parents=True)
    shutil.copy(saved / "book.gnucash", other)
    shutil.copy(saved / "app.db", other / "data")
    settings = replace(real, book=type(real.book)(other / "book.gnucash"), data=type(real.data)(other / "data"))
    with TestClient(create_app(settings, cloudflare), base_url=ORIGIN) as client:
        assert seen(client) == before
    assert before[1] and "Pay to Example Bank" in before[0] and "PRIVATE" not in before[0]


def test_hostile_logos(shop):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    def png(width, height, *chunks):
        start = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        return b"\x89PNG\r\n\x1a\n" + start + b"".join(chunks) + chunk(b"IEND", b"")

    bomb = chunk(b"zTXt", b"a\0\0" + zlib.compress(b"x" * 200_000_000, 9))
    pixels = chunk(b"IDAT", zlib.compress(b"\0\0\0\0"))
    for data in (png(1, 1, bomb, pixels), png(2**31 - 1, 2**31 - 1, pixels), png(0, 0, pixels), png(5000, 4999),
                 b"%PDF-1.4\n" + picture(), b"GIF89a" + picture(), picture("TIFF"), picture("ICO", size=(16, 16)),
                 b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n"):  # fmt: skip
        response = send_logo(shop, data)
        assert response.status_code == 422, (data[:12], response.text)
    shop("GET", "/settings/logo", expect=404)
    for size in ((1, 9000), (9000, 1)):  # shrinks to no width at all if nobody watches
        done = send_logo(shop, picture(size=size)).json()
        assert done["width"] >= 1 <= done["height"], done
    made = shop("POST", "/invoices", draft(shop))
    assert shop.client.get(f"{V1}/invoices/{made['id']}.pdf", headers=headers()).status_code == 200
    # A refused picture leaves the old one in place.
    assert send_logo(shop, b"text").status_code == 422
    assert shop("DELETE", "/settings/logo", role="admin") == {"deleted": True}
    assert b"/Image" not in shop.client.get(f"{V1}/invoices/{made['id']}.pdf", headers=headers()).content


def test_pdfs_wait_for_their_turn(monkeypatch, tmp_path):
    """Each may need a gigabyte."""
    running = most = 0

    async def slow(html, logo):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return html

    async def several():
        reports = api_reports.Reports(tmp_path / "book")
        return await asyncio.gather(*(reports.pdf(n) for n in range(4)))

    monkeypatch.setattr(api_reports, "to_pdf", slow)
    assert asyncio.run(several()) == [0, 1, 2, 3] and most == 1


@needs_reports
def test_pdf_agrees_with_the_gnucash_report(shop, tmp_path):
    """The same figures as GnuCash's own printed invoice."""
    made = part_paid(shop)
    run = shop("POST", "/reports/invoice/run", {"options": {"invoice": made["id"]}}, role="viewer", expect=200)
    report = shop.client.get(run["url"], headers=headers("viewer")).text
    page = pdf_text(shop.client.get(f"{V1}/invoices/{made['id']}.pdf", headers=headers()).content, tmp_path)
    figures = [set(re.findall(r"\$([0-9,]+\.[0-9]{2})", text)) for text in (report, page)]
    assert figures[0] == figures[1] == {"33.33", "89.99", "7.42", "97.41", "40.00", "57.41"}


def test_logo(shop, tmp_path):
    path = "/settings/logo"
    shop("GET", path, role="viewer", expect=404)
    shop("DELETE", path, role="admin", expect=404)
    made = part_paid(shop)
    pdf = f"{V1}/invoices/{made['id']}.pdf"
    assert b"/Image" not in shop.client.get(pdf, headers=headers()).content
    secret = b"<script>hidden words</script>"
    for data in (picture() + secret, picture("JPEG", comment=secret), picture("PNG", mode="RGBA"),
                 picture("JPEG", mode="CMYK")):  # fmt: skip
        response = send_logo(shop, data)
        assert response.status_code == 200, response.text
        assert (response.json()["width"], response.json()["height"]) == (300, 100)
        kept = shop.client.get(V1 + path, headers=headers("viewer"))
        assert kept.headers["content-type"] == "image/png" and kept.content.startswith(b"\x89PNG")
        assert b"hidden" not in kept.content  # drawn afresh, so nothing else in the file survives
    assert send_logo(shop, picture(size=(4000, 1000))).json()["width"] == 1200
    assert b"/Image" in shop.client.get(pdf, headers=headers()).content
    for role in ("viewer", "editor"):
        assert send_logo(shop, picture(), role).status_code == 403
        shop("DELETE", path, role=role, expect=403)
    assert shop("DELETE", path, role="admin") == {"deleted": True}
    shop("GET", path, expect=404)
    rows = shop("GET", "/audit?op=settings.logo", role="admin")["items"]
    assert len(rows) == 6 and rows[0]["after"] is None and rows[0]["before"]["width"] == 1200


def test_bad_logos(shop):
    whole = picture(size=(600, 600))
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'
    for data in (b"", b"text", svg, picture("GIF"), picture("BMP"), whole[: len(whole) // 2],
                 picture(size=(6000, 6000), mode="1")):  # fmt: skip
        response = send_logo(shop, data)
        assert (response.status_code, response.json()["error"]["field"]) == (422, "file"), response.text
    assert send_logo(shop, b"x" * (2 * 1024 * 1024 + 1)).status_code == 413
    assert send_logo(shop, picture(), kind="image/png").status_code == 422
    shop("GET", "/settings/logo", expect=404)


def test_pdf_page_loads_nothing(tmp_path):
    """Neither the network nor local files, whatever the page asks for."""
    (tmp_path / "secret.txt").write_text("the secret text")
    (tmp_path / "secret.png").write_bytes(picture())
    secret, image = (tmp_path / "secret.txt").as_uri(), (tmp_path / "secret.png").as_uri()
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(0.2)
        web = f"http://127.0.0.1:{server.getsockname()[1]}"
        html = f"""<link rel="stylesheet" href="{web}/a.css"><link rel="attachment" href="{secret}">
            <style>@import "{secret}"; p {{ background: url({web}/b.png) }}</style>
            <img src="{image}"><img src="{web}/c.png"><img src="logo:"><p>Still here</p>"""
        content = asyncio.run(api_pdf.to_pdf(html))
        with pytest.raises(TimeoutError):
            server.accept()
    assert "Still here" in pdf_text(content, tmp_path)
    assert b"EmbeddedFile" not in content and b"/Image" not in content
    assert b"/Image" in asyncio.run(api_pdf.to_pdf(html, picture()))  # only the logo sent with it


def test_pdf_needs_no_gtk():
    code = (f"import sys, runpy; m = runpy.run_path({api_pdf.__file__!r});"
            "sys.stdout.buffer.write(m['make_pdf'](bytes(8) + b'<p>x</p>'));"
            "sys.stderr.write(open('/proc/self/maps').read())")  # fmt: skip
    done = subprocess.run(["/usr/bin/python3", "-I", "-c", code], capture_output=True)
    maps = done.stderr.decode()
    assert done.stdout.startswith(b"%PDF-") and "libpango" in maps
    assert "gtk" not in maps.lower() and "gdk" not in maps.lower()


def test_pdf_failures_are_reported(monkeypatch, caplog):
    monkeypatch.setattr(api_pdf, "TIMEOUT", 0.05)
    with pytest.raises(ApiError) as caught:
        asyncio.run(api_pdf.to_pdf("<p>x</p>"))
    assert caught.value.code == "unavailable" and "stopped after 0.05 seconds" in caplog.text
    monkeypatch.setattr(api_pdf, "TIMEOUT", 60)
    monkeypatch.setattr(api_pdf, "MEMORY", 20 * 1024 * 1024)
    for job in (api_pdf.to_pdf("<p>x</p>"), api_pdf.to_logo(picture())):
        with pytest.raises(ApiError) as caught:
            asyncio.run(job)
        assert caught.value.code == "engine"
    assert "pdf failed (" in caplog.text and "picture failed (" in caplog.text


@pytest.mark.parametrize("program, reason", [
    ("import os; os.kill(os.getpid(), 9)", "killed by SIGKILL, 15 bytes to work on): no message"),
    ("raise MemoryError", "MemoryError"),
    ("raise SystemExit(3)", "status 3"),  # means a refused picture only when it was given one
    ("print('nothing')", "8 bytes that are not a PDF"),
])  # fmt: skip
def test_the_log_says_why_a_pdf_failed(monkeypatch, tmp_path, caplog, program, reason):
    """One failed without a word: the system had killed it."""
    (tmp_path / "broken.py").write_text(program)
    monkeypatch.setattr(api_pdf, "__file__", str(tmp_path / "broken.py"))
    with pytest.raises(ApiError) as caught:
        asyncio.run(api_pdf.to_pdf("<p>x</p>"[:7]))
    assert reason in caplog.text and "Try again" in caught.value.message


def test_pdf_process_says_when_it_failed():
    """It leaves without Python's usual ending, which must not hide a failure."""

    def run(job, data, out=subprocess.DEVNULL):
        command = ["/usr/bin/python3", "-I", api_pdf.__file__, job]
        return subprocess.run(command, input=data, stdout=out, stderr=subprocess.DEVNULL).returncode

    page = bytes(8) + b"<p>Hello</p>"
    assert run("pdf", page) == 0
    with open("/dev/full", "wb") as full:
        assert run("pdf", page, full) not in (0, api_pdf.REFUSED)
    assert run("pdf", b"short") not in (0, api_pdf.REFUSED)
    assert run("picture", b"not a picture") == api_pdf.REFUSED
