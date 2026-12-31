"""Quotes against the real engine: never in the accounts, never among the invoices."""
import asyncio
import datetime

import pytest

from web.engine.book import Book
from web.engine.errors import OpError
from web.reports import ReportError, run_report

from .test_business import FUTURE, Shop, shop  # noqa: F401


def quote(shop, **extra):  # noqa: F811
    owner = shop.customer()
    tax = shop.tax(("Tax", "8.25", "percent"))
    return shop("quotes.create", owner_id=owner["id"], date_opened="2026-01-10", lines=[
        {"account_id": shop.id["Sales"], "description": "Hosting", "quantity": "24", "price": "23",
         "taxable": False, "tax_table_id": None},
        {"account_id": shop.id["Service"], "description": "Design", "price": "1800",
         "taxable": True, "tax_table_id": tax}], **extra)


def test_a_quote_stays_out_of_everything_else(shop):  # noqa: F811
    before = shop.balances()
    made = quote(shop, intro="Problem:\n\nSolution", valid_until=FUTURE)
    assert (made["number"], made["kind"], made["status"]) == ("Q-0001", "quote", "open")
    assert (made["subtotal"], made["tax"], made["total"]) == ("2352.00", "148.50", "2500.50")
    assert made["intro"] == "Problem:\n\nSolution" and made["valid_until"] == FUTURE
    assert shop("invoices.list")["items"] == [] and shop("bills.list")["items"] == []
    assert [q["id"] for q in shop("quotes.list")["items"]] == [made["id"]]
    assert shop.balances() == before
    assert shop("customers.open_items", id=made["owner_id"])["documents"] == []
    for op in ("get", "print_data"):
        with pytest.raises(OpError):
            shop(f"invoices.{op}", id=made["id"])
    with pytest.raises(OpError):
        shop("invoices.post", id=made["id"], version=made["version"], date="2026-01-10")
    with pytest.raises(OpError):
        shop("invoices.delete", id=made["id"], version=made["version"])
    # The first invoice still gets the first number.
    first = shop.draft({"id": made["owner_id"]}, "5")
    assert first["number"] == "000001"
    with pytest.raises(OpError):
        shop("quotes.get", id=first["id"])
    shop.reopen()
    assert shop("quotes.get", id=made["id"]) == made


def test_answers_and_expiry(shop):  # noqa: F811
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    made = quote(shop, valid_until=yesterday)
    assert made["status"] == "expired"
    assert [q["id"] for q in shop("quotes.list", status="expired")["items"]] == [made["id"]]
    assert shop("quotes.list", status="open")["items"] == []
    yes = shop("quotes.answer", id=made["id"], version=made["version"], answer="accepted")
    assert yes["status"] == "accepted" and yes["version"] != made["version"]
    with pytest.raises(OpError, match="Open it again"):
        shop("quotes.update", id=made["id"], version=yes["version"], intro="Changed afterwards")
    with pytest.raises(OpError):
        shop("quotes.answer", id=made["id"], version=made["version"], answer="declined")
    again = shop("quotes.answer", id=made["id"], version=yes["version"], answer="open")
    changed = shop("quotes.update", id=made["id"], version=again["version"], valid_until=None,
                   intro="New", number="1001", lines=again["lines"][:1])
    assert (changed["status"], changed["valid_until"], changed["intro"]) == ("open", None, "New")
    assert (changed["number"], changed["total"]) == ("1001", "552.00")
    for wrong in ({"answer": "maybe"}, {"answer": "expired"}):
        with pytest.raises(OpError):
            shop("quotes.answer", id=made["id"], version=changed["version"], **wrong)


def test_a_quote_becomes_a_draft_invoice(shop):  # noqa: F811
    made = quote(shop, intro="Long text", notes="Ours")
    invoice = shop("quotes.invoice", id=made["id"], version=made["version"], request_id="r-quote-1")
    assert shop("quotes.invoice", id=made["id"], version=made["version"],
                request_id="r-quote-1") == invoice
    assert (invoice["kind"], invoice["status"], invoice["number"]) == ("invoice", "draft", "000001")
    assert (invoice["total"], invoice["reference"]) == (made["total"], "Quote Q-0001")
    assert invoice["notes"] == "Ours" and "intro" not in invoice
    now = shop("quotes.get", id=made["id"])
    assert now["status"] == "accepted" and now["lines"] == made["lines"]
    assert now["invoices"] == [{"id": invoice["id"], "number": "000001"}]
    with pytest.raises(OpError):  # somebody who still sees the open quote
        shop("quotes.invoice", id=made["id"], version=made["version"], request_id="r-quote-2")
    shop.post(invoice, apply_credit=False)
    assert shop.balance("Receivable") == made["total"]
    copy = shop("quotes.duplicate", id=made["id"])
    assert (copy["number"], copy["status"], copy["intro"]) == ("Q-0002", "open", "Long text")
    assert copy["invoices"] == [] and copy["total"] == made["total"]
    shop("quotes.delete", id=copy["id"], version=copy["version"])
    shop("quotes.delete", id=made["id"], version=now["version"])
    assert shop("quotes.list")["items"] == []
    assert shop("invoices.get", id=invoice["id"])["status"] != "draft"


def test_numbers_and_text_limits(shop):  # noqa: F811
    made = quote(shop, number="Q-0041", intro="x" * 10000)
    assert shop("quotes.duplicate", id=made["id"])["number"] == "Q-0042"
    with pytest.raises(OpError, match="Another quote"):
        shop("quotes.create", owner_id=made["owner_id"], number="Q-0041")
    with pytest.raises(OpError):
        shop("quotes.create", owner_id=made["owner_id"], intro="x" * 10001)
    with pytest.raises(OpError):
        shop("quotes.create", owner_id=made["owner_id"], valid_until="soon")
    shop.reopen()
    assert shop("quotes.get", id=made["id"])["intro"] == "x" * 10000


def test_two_people_cannot_both_invoice_an_accepted_quote(shop):  # noqa: F811
    made = quote(shop)
    seen = shop("quotes.answer", id=made["id"], version=made["version"], answer="accepted")
    first = shop("quotes.invoice", id=made["id"], version=seen["version"], request_id="r-person-1")
    with pytest.raises(OpError) as refused:
        shop("quotes.invoice", id=made["id"], version=seen["version"], request_id="r-person-2")
    assert refused.value.code == "stale"
    assert [i["id"] for i in shop("invoices.list")["items"]] == [first["id"]]
    # Asking again after looking makes a second one, as the page says.
    now = shop("quotes.get", id=made["id"])
    shop("quotes.invoice", id=made["id"], version=now["version"], request_id="r-person-3")
    assert len(shop("quotes.get", id=made["id"])["invoices"]) == 2


def test_no_report_shows_a_quote_as_an_invoice(shop):  # noqa: F811
    made = quote(shop)
    invoice = shop("quotes.invoice", id=made["id"], version=made["version"])
    path = shop.book.path
    shop.book.close()
    try:
        assert "Hosting" in asyncio.run(run_report(path, "invoice", {"invoice": invoice["id"]}))
        with pytest.raises(ReportError) as refused:
            asyncio.run(run_report(path, "invoice", {"invoice": made["id"]}))
        assert refused.value.code == "not_found"
    finally:
        shop.book = Book.open(path)
