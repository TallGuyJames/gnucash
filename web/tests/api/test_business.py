"""Customers, invoices, bills and payments through the API, with the real engine."""

import asyncio
import os
import signal
import sqlite3
import subprocess
from contextlib import closing
from decimal import Decimal

import pytest

from web.api import pdf as api_pdf
from web.api import reports as api_reports
from web.api.errors import ApiError

from .conftest import ADMIN, PEOPLE, headers, wait_until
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


@needs_reports
def test_invoice_pdf(shop, tmp_path):
    settings = shop("GET", "/settings")
    shop("PATCH", "/settings", {"version": settings["version"], "company": {
        "name": "Example <b>& Sons</b>", "address": "9 Sample Street\nExampletown", "email": "books@example.com"}},
        role="admin")  # fmt: skip
    made = shop("POST", "/invoices", draft(shop, number="A/1 é\"x"))
    shop("POST", f"/invoices/{made['id']}/post", {"version": made["version"], "date": "2026-01-06"})
    response = shop.client.get(f"{V1}/invoices/{made['id']}.pdf", headers=headers("viewer"))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="invoice-A1x.pdf"'
    text = pdf_text(response.content, tmp_path)
    for wanted in ("Example <b>& Sons</b>", "9 Sample Street", "Synthetic Customer", "1 Example Road", "Widgets",
                   "33.33", "89.99", "7.42", "97.41"):  # fmt: skip
        assert wanted in text, text
    assert shop.client.get(f"{V1}/invoices/{'0' * 32}.pdf", headers=headers()).status_code == 404
    assert shop.client.get(f"{V1}/invoices/{made['id']}.pdf").status_code == 401


def pages(shop, document, tmp_path):
    response = shop.client.get(f"{V1}/invoices/{document['id']}.pdf", headers=headers("viewer"))
    assert response.status_code == 200, response.text
    return pdf_text(response.content, tmp_path).split("\f")[:-1]


@needs_reports
def test_invoice_pdf_keeps_amounts_on_the_page(shop, tmp_path):
    """A long word used to push every amount past the edge of the paper."""
    line = {"account_id": shop.id["Sales"], "quantity": "2", "price": "61.73"}
    attack = "</td></table><script>x</script><style>*{display:none}</style>&lt;"
    made = shop("POST", "/invoices", draft(shop, notes=f"Pay soon.\n{attack}", reference="R" * 300, lines=[
        line | {"description": "W" * 1900}, line | {"description": "word " * 390},
        line | {"description": attack}]))  # fmt: skip
    text = "\n".join(pages(shop, made, tmp_path))
    assert text.count("$123.46") == 3 and "Pay soon." in text and "<script>" in text
    for wanted in (made["subtotal"], made["tax"], made["total"]):
        assert f"${wanted}" in text, text


@needs_reports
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


@needs_reports
def test_long_invoice_pdf_starts_on_the_first_page(shop, tmp_path):
    lines = [{"account_id": shop.id["Sales"], "price": "1.00", "description": f"Item {n}."} for n in range(60)]
    first, *others = pages(shop, shop("POST", "/invoices", draft(shop, lines=lines)), tmp_path)
    assert "Item 0." in first and "Item 20." in first and "Page 1 of 2" in first
    assert len(others) == 1 and "Item 59." in others[0]
    assert "Description" in others[0]  # the headings are repeated


@needs_reports
def test_credit_note_pdf_does_not_ask_for_money(shop, tmp_path):
    made = shop("POST", "/invoices", draft(shop, credit_note=True))
    (text,) = pages(shop, made, tmp_path)
    assert "Credit note #" in text and "Credit left" in text and "Amount Due" not in text


def test_pdfs_wait_for_their_turn(monkeypatch, tmp_path):
    """Each may need a gigabyte."""
    running = most = 0

    async def slow(html):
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


def test_pdf_page_loads_nothing(tmp_path):
    """Neither the network nor local files, whatever the page asks for."""
    (tmp_path / "secret.txt").write_text("the secret text")
    secret = (tmp_path / "secret.txt").as_uri()
    html = f"""<link rel="stylesheet" href="http://127.0.0.1:9/a.css"><link rel="attachment" href="{secret}">
        <style>@import "{secret}"; p {{ background: url(http://127.0.0.1:9/b.png) }}</style>
        <img src="{secret}"><p>Still here</p>"""
    content = asyncio.run(api_pdf.to_pdf(html))
    assert "Still here" in pdf_text(content, tmp_path)
    assert b"EmbeddedFile" not in content and b"/Image" not in content
    with pytest.raises(ValueError, match="may not load"):
        api_pdf._refuse(secret)


def test_pdf_needs_no_gtk():
    code = (f"import sys, runpy, io; m = runpy.run_path({api_pdf.__file__!r}); m['main']();"
            "sys.stderr.write(open('/proc/self/maps').read())")  # fmt: skip
    done = subprocess.run(["/usr/bin/python3", "-I", "-c", code], input=b"<p>x</p>", capture_output=True)
    maps = done.stderr.decode()
    assert done.stdout.startswith(b"%PDF-") and "libpango" in maps
    assert "gtk" not in maps.lower() and "gdk" not in maps.lower()


def test_pdf_failures_are_reported(monkeypatch):
    monkeypatch.setattr(api_pdf, "TIMEOUT", 0.05)
    with pytest.raises(ApiError) as caught:
        asyncio.run(api_pdf.to_pdf("<p>x</p>"))
    assert caught.value.code == "unavailable"
    monkeypatch.setattr(api_pdf, "TIMEOUT", 60)
    monkeypatch.setattr(api_pdf, "MEMORY", 20 * 1024 * 1024)
    with pytest.raises(ApiError) as caught:
        asyncio.run(api_pdf.to_pdf("<p>x</p>"))
    assert caught.value.code == "engine"
