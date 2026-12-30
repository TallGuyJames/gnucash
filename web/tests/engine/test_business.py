"""Customers, vendors, invoices, bills, credit notes and payments, against the real engine.

`settled` checks the books after every scenario: nothing unbalanced, no imbalance account,
and the receivable account equal to what the documents and unused payments add up to.
"""
import datetime
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
from decimal import Decimal
from fractions import Fraction

import pytest

from web.engine import registry
from web.engine.book import Book
from web.engine.errors import OpError

from .conftest import Direct

ACCOUNTS = {"Bank": "BANK", "Receivable": "RECEIVABLE", "Payable": "PAYABLE", "Sales": "INCOME",
            "Service": "INCOME", "Rent": "EXPENSE", "Supplies": "EXPENSE", "Tax": "LIABILITY",
            "County": "LIABILITY"}
TODAY = datetime.date.today()
FUTURE = (TODAY + datetime.timedelta(days=60)).isoformat()


class Shop(Direct):
    """A small synthetic business."""

    def __init__(self, book):
        super().__init__(book)
        self.id = {a["name"]: a["id"] for a in self("accounts.list")["items"]}

    def reopen(self):
        path = self.book.path
        self.book.close()
        self.book = Book.open(path)

    def balance(self, name):
        return self("accounts.get", id=self.id[name])["balance"]

    def balances(self):
        return {a["name"]: a["balance"] for a in self("accounts.list")["items"]}

    def customer(self, name="Synthetic Customer", **extra):
        return self("customers.create", name=name, **extra)

    def vendor(self, name="Synthetic Vendor", **extra):
        return self("vendors.create", name=name, **extra)

    def tax(self, *rates, name="Tax"):
        return self("tax_tables.create", name=name, entries=[
            {"account_id": self.id[a], "amount": rate, "type": kind}
            for a, rate, kind in rates])["id"]

    def draft(self, owner, *prices, kind="invoices", **extra):
        account = self.id["Sales" if kind == "invoices" else "Rent"]
        return self(f"{kind}.create", owner_id=owner["id"], date_opened="2026-01-10",
                    lines=[{"account_id": account, "price": p} if isinstance(p, str)
                           else {"account_id": account} | p for p in prices], **extra)

    def post(self, document, date="2026-01-10", **extra):
        return self(f"{document['kind']}s.post", id=document["id"],
                    version=document["version"], date=date, **extra)

    def invoice(self, owner, *prices, date="2026-01-10", due_date=None, **extra):
        return self.post(self.draft(owner, *prices, **extra), date=date, due_date=due_date)

    def bill(self, owner, *prices, **extra):
        return self.invoice(owner, *prices, kind="bills", **extra)

    def pay(self, owner, amount, *documents, date="2026-02-01", **extra):
        return self("payments.create", owner_id=owner["id"], date=date, amount=amount,
                    account_id=self.id["Bank"],
                    documents=[{"id": d["id"]} if "id" in d and "kind" in d else d
                               for d in documents], **extra)

    def again(self, thing):
        group = "payments" if thing["kind"] in ("payment", "refund", "credit") \
            else f"{thing['kind']}s"
        return self(f"{group}.get", id=thing["id"])

    def undo(self, payment, **extra):
        payment = self.again(payment)
        return self("payments.delete", id=payment["id"], version=payment["version"], **extra)

    def unpost(self, document):
        document = self.again(document)
        return self(f"{document['kind']}s.unpost", id=document["id"],
                    version=document["version"])


def settled(shop):
    names = {a["full_name"] for a in shop("accounts.list")["items"]}
    assert not any("mbalance" in name or "Orphan" in name for name in names), names
    for transaction in shop("transactions.list", limit=1000)["items"]:
        assert sum(Decimal(s["value"]) for s in transaction["splits"]) == 0
    for group, documents, account, sign in (("customers", "invoices", "Receivable", 1),
                                            ("vendors", "bills", "Payable", -1)):
        owed = sign * Decimal(shop.balance(account))
        shown = shop(f"{documents}.list", limit=1000)["items"]
        open_total = sum(Decimal(d["balance"]) * (-1 if d["credit_note"] else 1)
                         for d in shown if d["status"] != "draft")
        owners = shop(f"{group}.list", limit=1000)["items"]
        unused = sum(Decimal(o["unused_credit"]) for o in owners)
        assert owed == open_total - unused
        # The engine keeps its own running balance for each owner. It must agree.
        assert sum(Decimal(o["balance"]) for o in owners) == open_total
        aging = shop(f"{group}.aging", date="2999-01-01")["currencies"]
        assert sum(Decimal(entry["totals"]["total"]) for entry in aging) == owed
        assert all(Decimal(entry["unlinked"]) == 0 for entry in aging)
        for owner in owners:
            activity = shop(f"{group}.activity", id=owner["id"], limit=1000)["items"]
            assert Decimal(activity[0]["running_balance"] if activity else 0) == (
                Decimal(owner["balance"]) - Decimal(owner["unused_credit"]))


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / "shop.gnucash"
    with Book.create(path) as book:
        for name, kind in ACCOUNTS.items():
            registry.call(book, "accounts.create", {"name": name, "type": kind})
    shop = Shop(Book.open(path))
    yield shop
    if shop.book.session:
        settled(shop)
        before = snapshot(shop)
        shop.reopen()
        assert snapshot(shop) == before  # every scenario survives a restart unchanged
        settled(shop)
        shop.book.close()


def snapshot(shop):
    everything = {"accounts": shop.balances(),
                  "transactions": shop("transactions.list", limit=1000)["items"]}
    for group in ("customers", "vendors", "invoices", "bills", "payments", "terms",
                  "tax_tables"):
        arguments = {} if group in ("terms", "tax_tables") else {"limit": 1000}
        everything[group] = [shop(f"{group}.get", id=item["id"])
                             for item in shop(f"{group}.list", **arguments)["items"]]
    return everything


def refused(code, field, function, *args, **kwargs):
    with pytest.raises(OpError) as caught:
        function(*args, **kwargs)
    assert (caught.value.code, caught.value.field) == (code, field), caught.value
    return caught.value.message


# Customers and vendors

def test_customer_life(shop):
    terms = shop("terms.create", name="Net 30", due_days=30)
    table = shop.tax(("Tax", "8.25", "percent"))
    made = shop.customer(
        address={"name": "A Person", "line1": "1 Example Road", "email": "a@example.com"},
        shipping_address={"line1": "2 Example Road"}, notes="Likes\nlines", discount="5",
        credit_limit="1000.00", terms_id=terms["id"], tax_table_id=table, tax_included=True)
    assert made["number"] == "000001" and made["active"] and made["currency"] == "USD"
    assert made["address"]["line1"] == "1 Example Road"
    assert made["shipping_address"]["line1"] == "2 Example Road"
    assert (made["discount"], made["credit_limit"]) == ("5", "1000.00")
    assert (made["terms_id"], made["tax_table_id"], made["tax_included"]) == (
        terms["id"], table, True)
    shop.reopen()
    assert shop("customers.get", id=made["id"]) == made
    # An address alone must reach the file too.
    moved = shop("customers.update", id=made["id"], version=made["version"],
                 address={"line1": "3 Example Road"})
    assert moved["address"] == made["address"] | {"line1": "3 Example Road"}
    shop.reopen()
    assert shop("customers.get", id=made["id"]) == moved
    refused("stale", "version", shop, "customers.update", id=made["id"],
            version=made["version"], name="Late")
    off = shop("customers.update", id=made["id"], version=moved["version"], active=False,
               terms_id=None, tax_table_id=None, tax_included=None)
    assert (off["active"], off["terms_id"], off["tax_table_id"], off["tax_included"]) == (
        False, None, None, None)
    assert shop("customers.list", active=True)["items"] == []
    assert [c["id"] for c in shop("customers.list", text="A@EXAMPLE")["items"]] == [made["id"]]


def test_vendor_and_customer_are_separate(shop):
    customer, vendor = shop.customer(), shop.vendor(address={"phone": "555 0100"})
    assert customer["number"] == vendor["number"] == "000001"
    assert "discount" not in vendor and "shipping_address" not in vendor
    refused("not_found", None, shop, "vendors.get", id=customer["id"])
    refused("invalid", None, shop, "vendors.create", name="X", discount="5")
    refused("invalid", "owner_id", shop, "bills.create", owner_id=customer["id"])


@pytest.mark.parametrize("change, code, field", [
    ({"name": " "}, "invalid", "name"), ({"name": None}, "invalid", "name"),
    ({"number": "000001"}, "conflict", "number"), ({"currency": "ZZZ"}, "invalid", "currency"),
    ({"terms_id": "0" * 32}, "invalid", "terms_id"), ({"terms_id": 5}, "invalid", "terms_id"),
    ({"tax_table_id": "x"}, "invalid", "tax_table_id"),
    ({"address": {"planet": "Mars"}}, "invalid", "address"),
    ({"address": None}, "invalid", "address"), ({"discount": "101"}, "invalid", "discount"),
    ({"discount": 5}, "invalid", "discount"), ({"credit_limit": "-1"}, "invalid", "credit_limit"),
    ({"active": "yes"}, "invalid", "active"), ({"tax_included": 1}, "invalid", "tax_included"),
    ({"colour": "red"}, "invalid", None)])
def test_bad_customers_change_nothing(shop, change, code, field):
    shop.customer()
    before = shop("customers.list")
    refused(code, field, shop, "customers.create", **({"name": "Other"} | change))
    assert shop("customers.list") == before
    # The counter did not move either.
    assert shop.customer("Next")["number"] == "000002"


def test_currency_is_fixed_once_used(shop):
    customer = shop.customer()
    euro = shop("customers.update", id=customer["id"], version=customer["version"],
                currency="EUR")
    back = shop("customers.update", id=customer["id"], version=euro["version"], currency="USD")
    shop.draft(back, "10.00")
    refused("conflict", "currency", shop, "customers.update", id=customer["id"],
            version=back["version"], currency="EUR")


def test_numbers_skip_ones_typed_by_hand(shop):
    shop.customer(number="000001")
    assert shop.customer("Two")["number"] == "000002"
    customer = shop.customer("Three")
    shop.draft(customer, "1.00", number="000002")
    assert [shop.draft(customer, "1.00")["number"] for _ in range(3)] == [
        "000001", "000003", "000004"]
    refused("conflict", "number", shop.draft, customer, "1.00", number="000004")
    assert shop.draft(shop.vendor(), "1.00", kind="bills")["number"] == "000001"


def test_lists_have_pages(shop):
    made = [shop.customer(f"Customer {n:02d}")["id"] for n in range(7)]
    seen, cursor = [], None
    while True:
        page = shop("customers.list", limit=3, cursor=cursor)
        seen += [c["id"] for c in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == made
    refused("stale", "cursor", shop, "customers.list", cursor="gone")


# Billing terms and tax tables

@pytest.mark.parametrize("settings, posted, due", [
    ({"due_days": 30}, "2026-01-31", "2026-03-02"),
    ({"due_days": 0}, "2026-01-31", "2026-01-31"),
    ({"type": "day_of_month", "due_days": 20, "cutoff": 19}, "2026-06-14", "2026-07-20"),
    ({"type": "day_of_month", "due_days": 20, "cutoff": 19}, "2026-06-22", "2026-08-20"),
    ({"type": "day_of_month", "due_days": 31, "cutoff": 31}, "2026-01-10", "2026-02-28")])
def test_terms_set_the_due_date(shop, settings, posted, due):
    terms = shop("terms.create", name="Terms", **settings)
    assert shop("terms.due_date", id=terms["id"], date=posted) == {"due_date": due}
    customer = shop.customer(terms_id=terms["id"])
    assert shop.invoice(customer, "10.00", date=posted)["due_date"] == due
    # A date given by hand wins.
    assert shop.invoice(customer, "10.00", date=posted, due_date=FUTURE)["due_date"] == FUTURE


def test_terms_can_change_without_touching_posted(shop):
    terms = shop("terms.create", name="Net 10", due_days=10, discount_days=5, discount="2")
    customer = shop.customer(terms_id=terms["id"])
    posted, draft = shop.invoice(customer, "10.00"), shop.draft(customer, "10.00")
    changed = shop("terms.update", id=terms["id"], version=terms["version"], due_days=20)
    assert (changed["due_days"], changed["discount"]) == (20, "2")
    assert shop.again(posted)["due_date"] == "2026-01-20"
    assert shop.again(posted)["terms_id"] == terms["id"]
    assert shop.post(draft)["due_date"] == "2026-01-30"
    assert len(shop("terms.list")["items"]) == 1  # the engine's private copies stay hidden
    # Unposting picks the current terms up again.
    assert shop.post(shop.unpost(posted))["due_date"] == "2026-01-30"
    refused("conflict", "name", shop, "terms.create", name="Net 10")
    refused("invalid", "due_days", shop, "terms.create", name="X", due_days=True)
    refused("invalid", "due_days", shop, "terms.create", name="X", type="day_of_month")
    refused("invalid", "discount_days", shop, "terms.create", name="X", due_days=5,
            discount_days=6)


def test_tax_table_can_change_without_touching_posted(shop):
    table = shop.tax(("Tax", "10", "percent"))
    customer = shop.customer(tax_table_id=table)
    posted, draft = shop.invoice(customer, "100.00"), shop.draft(customer, "100.00")
    assert posted["tax"] == draft["tax"] == "10.00"
    now = shop("tax_tables.get", id=table)
    changed = shop("tax_tables.update", id=table, version=now["version"], name="New rate",
                   entries=[{"account_id": shop.id["Tax"], "amount": "20"}])
    assert [(e["type"], e["amount"]) for e in changed["entries"]] == [("percent", "20")]
    assert shop.again(posted)["total"] == "110.00"
    assert shop.again(posted)["lines"][0]["tax_table_id"] == table
    fresh = shop.again(draft)
    assert fresh["total"] == "120.00"
    # The person who saw 110.00 must look again before posting 120.00.
    refused("stale", "version", shop.post, draft)
    assert shop.post(fresh)["total"] == "120.00"
    assert shop.unpost(posted)["total"] == "120.00"
    assert [t["name"] for t in shop("tax_tables.list")["items"]] == ["New rate"]


def test_rates_a_draft_cannot_be_worked_out_with_are_refused(shop):
    """One such draft would make the list of all invoices fail."""
    table = shop.tax(("Tax", "5", "percent"))
    customer = shop.customer(tax_table_id=table)
    draft = shop.draft(customer, *[{"quantity": "0.333333", "price": "33.3333",
                                    "tax_included": True}] * 30)
    now = shop("tax_tables.get", id=table)
    rates = [{"account_id": shop.id["Tax"], "amount": "8.875123"},
             {"account_id": shop.id["County"], "amount": "1.123457"}]
    # An OpError, not an EngineFault: the worker does not have to restart.
    assert draft["number"] in refused("conflict", "entries", shop, "tax_tables.update", id=table,
                                      version=now["version"], name="Other", entries=rates)
    assert shop("tax_tables.get", id=table) == now and shop.again(draft) == draft
    shop.reopen()
    assert shop("tax_tables.get", id=table) == now and shop.again(draft) == draft
    shop("tax_tables.update", id=table, version=now["version"],
         entries=[rates[0] | {"amount": "20"}])
    gross = Fraction("0.333333") * Fraction("33.3333") * 30
    assert Decimal(shop.again(draft)["tax"]) == cents(gross / 6)


def test_bad_tax_tables(shop):
    ok = {"account_id": shop.id["Tax"], "amount": "5"}
    for entries, field in (([], "entries"), ([ok | {"amount": "101"}], "entries.0.amount"),
                           ([ok | {"amount": "-1"}], "entries.0.amount"),
                           ([ok, ok | {"type": "guess"}], "entries.1.type"),
                           ([ok | {"account_id": shop.id["Receivable"]}], "entries.0.account_id"),
                           ([ok | {"account_id": None}], "entries.0.account_id")):
        refused("invalid", field, shop, "tax_tables.create", name="Bad", entries=entries)
    assert shop("tax_tables.list")["items"] == []


# Amounts

def cents(value):
    value = Fraction(value) * 100
    whole = abs(value.numerator) * 2 + value.denominator
    whole = whole // (2 * value.denominator)
    return Decimal(whole if value >= 0 else -whole) / 100


@pytest.mark.parametrize("line, subtotal, tax", [
    ({"quantity": "3", "price": "33.33"}, "99.99", "8.25"),
    ({"quantity": "3", "price": "33.33", "discount": "10"}, "89.99", "7.42"),
    ({"quantity": "3", "price": "33.33", "discount": "10", "discount_how": "same_time"},
     "89.99", "8.25"),
    ({"quantity": "3", "price": "33.33", "discount": "10", "discount_how": "after_tax"},
     "89.17", "8.25"),
    ({"quantity": "1", "price": "50.00", "discount": "7.55", "discount_type": "amount"},
     "42.45", "3.50"),
    ({"quantity": "1", "price": "100.00", "tax_included": True}, "92.38", "7.62"),
    ({"quantity": "0.333333", "price": "10.00"}, "3.33", "0.27"),
    ({"quantity": "1.5", "price": "0.05"}, "0.08", "0.01"),
    ({"quantity": "1000", "price": "0.0015"}, "1.50", "0.12"),
    ({"quantity": "-1", "price": "10.00"}, "-10.00", "-0.83"),
    ({"quantity": "1", "price": "10.00", "taxable": False}, "10.00", "0.00")])
def test_line_amounts(shop, line, subtotal, tax):
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "8.25", "percent")))
    made = shop.draft(customer, line, "500.00")
    assert (made["lines"][0]["subtotal"], made["lines"][0]["tax"]) == (subtotal, tax)
    posted = shop.post(made)
    assert posted["total"] == made["total"] == shop.balance("Receivable")
    assert Decimal(posted["total"]) == Decimal(posted["subtotal"]) + Decimal(posted["tax"])
    assert shop.balance("Sales") == f"-{posted['subtotal']}"
    assert shop.balance("Tax") == f"-{posted['tax']}"


def test_tax_included_with_two_rates_rounds_and_balances(shop):
    table = shop.tax(("Tax", "6.25", "percent"), ("County", "1.375", "percent"))
    customer = shop.customer(tax_table_id=table, tax_included=True)
    for price in ("9.99", "19.99", "0.01", "0.07", "1234.56", "100.00"):
        posted = shop.invoice(customer, price, price, price)
        net = Fraction(price) / (1 + Fraction("7.625") / 100)
        assert [line["subtotal"] for line in posted["lines"]] == [f"{cents(net):.2f}"] * 3
        by_account = {t["account_name"]: Decimal(t["amount"]) for t in posted["taxes"]}
        assert by_account == {"Tax": cents(net * 3 * Fraction("6.25") / 100),
                              "County": cents(net * 3 * Fraction("1.375") / 100)}
        assert Decimal(posted["total"]) == 3 * cents(net) + sum(by_account.values())


def test_fixed_tax_amounts(shop):
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "2.50", "amount")))
    posted = shop.invoice(customer, {"quantity": "4", "price": "10.00"})
    assert (posted["subtotal"], posted["tax"], posted["total"]) == ("40.00", "2.50", "42.50")


def test_random_documents_are_exact(shop):
    """Compare the engine with an independent exact calculation, and post every one."""
    rng = random.Random(20260110)
    table = shop.tax(("Tax", "8.875", "percent"), ("County", "0.5", "percent"))
    customer, vendor = shop.customer(), shop.vendor()
    for number in range(60):
        kind = rng.choice(("invoices", "bills"))
        lines, wanted, taxes = [], Decimal(0), {"Tax": Fraction(0), "County": Fraction(0)}
        for _ in range(rng.randint(1, 6)):
            # Hours to three places at a price in cents, or a fine price for a coarse count.
            fine = rng.random() < 0.5
            quantity = f"{rng.randint(1, 999)}.{rng.randint(0, 999):03d}"[:-1 if fine else None]
            price = (f"{rng.randint(0, 99)}.{rng.randint(1, 9999):04d}" if fine
                     else f"{rng.randint(0, 9999)}.{rng.randint(1, 99):02d}")
            line = {"quantity": quantity, "price": price, "taxable": rng.random() < 0.7,
                    "tax_table_id": table, "tax_included": rng.random() < 0.5}
            net = Fraction(quantity) * Fraction(price)
            if line["taxable"] and line["tax_included"]:
                net /= 1 + Fraction("9.375") / 100
            if kind == "invoices":
                line["discount"] = f"{rng.randint(0, 40)}.{rng.randint(0, 99):02d}"
                net *= 1 - Fraction(line["discount"]) / 100
            lines.append(line)
            wanted += cents(net)
            if line["taxable"]:
                taxes["Tax"] += net * Fraction("8.875") / 100
                taxes["County"] += net * Fraction("0.5") / 100
        owner = customer if kind == "invoices" else vendor
        posted = shop.invoice(owner, *lines, kind=kind)
        assert Decimal(posted["subtotal"]) == wanted, lines
        assert Decimal(posted["tax"]) == sum(cents(t) for t in taxes.values()), lines
        assert Decimal(posted["balance"]) == Decimal(posted["total"])


def test_too_many_digits_are_refused_not_dropped(shop):
    """The engine's fractions are 64-bit. Past that it prints a warning and leaves the line
    out of the total, so such a line must never be saved."""
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "8.875", "percent")))
    refused("invalid", "lines.0", shop.draft, customer, {
        "quantity": "9876.543211", "price": "1234.567891", "discount": "33.33"})
    assert shop("invoices.list")["items"] == []


# Drafts

def test_draft_changes(shop):
    customer = shop.customer()
    draft = shop.draft(customer, {"price": "10.00", "description": "one"},
                       {"price": "20.00", "description": "two"}, reference="PO 7", notes="Hi")
    assert draft["status"] == "draft" and draft["balance"] == draft["total"] == "30.00"
    assert [x["description"] for x in draft["lines"]] == ["one", "two"]
    assert shop.balances()["Receivable"] == "0.00"  # a draft does not touch the books
    one, two = draft["lines"]
    third = {"account_id": shop.id["Service"], "price": "5.00", "description": "zero"}
    changed = shop("invoices.update", id=draft["id"], version=draft["version"], notes="",
                   lines=[third, two, {"id": one["id"], "price": "11.00"}])
    assert [(x["description"], x["subtotal"]) for x in changed["lines"]] == [
        ("zero", "5.00"), ("two", "20.00"), ("one", "11.00")]
    assert (changed["reference"], changed["notes"]) == ("PO 7", "")
    assert changed["lines"][1]["id"] == two["id"]
    refused("stale", "version", shop, "invoices.update", id=draft["id"],
            version=draft["version"], notes="late")
    fewer = shop("invoices.update", id=draft["id"], version=changed["version"],
                 lines=changed["lines"][:1], date_opened="2026-01-05", number="A-1")
    assert (len(fewer["lines"]), fewer["total"], fewer["number"], fewer["date_opened"]) == (
        1, "5.00", "A-1", "2026-01-05")
    # Sending back exactly what was read changes nothing.
    assert shop("invoices.update", id=draft["id"], version=fewer["version"],
                lines=fewer["lines"]) == fewer


def test_printed_note_is_apart_from_private_notes(shop):
    customer = shop.customer()
    draft = shop.draft(customer, "10.00", notes="Pays late", printed_note="Pay to Example Bank\né")
    assert (draft["notes"], draft["printed_note"]) == ("Pays late", "Pay to Example Bank\né")
    assert shop.draft(customer, "1.00")["printed_note"] == ""
    shop.reopen()
    assert shop.again(draft) == draft
    changed = shop("invoices.update", id=draft["id"], version=draft["version"], printed_note="B")
    assert (changed["notes"], changed["printed_note"]) == ("Pays late", "B")
    refused("stale", "version", shop, "invoices.update", id=draft["id"],
            version=draft["version"], printed_note="late")
    refused("invalid", "printed_note", shop, "invoices.update", id=draft["id"],
            version=changed["version"], printed_note=5)
    posted = shop.post(changed)
    assert posted["printed_note"] == "B"
    refused("conflict", None, shop, "invoices.update", id=draft["id"],
            version=posted["version"], printed_note="C")
    assert shop("invoices.duplicate", id=draft["id"])["printed_note"] == "B"
    # How to pay the invoice does not belong on its credit note.
    assert shop("invoices.duplicate", id=draft["id"], credit_note=True)["printed_note"] == ""
    draft = shop.unpost(posted)
    cleared = shop("invoices.update", id=draft["id"], version=draft["version"], printed_note="")
    shop.reopen()
    assert shop.again(draft) == cleared and cleared["printed_note"] == ""


def test_new_invoices_start_with_the_default_note(shop):
    def default(text):
        now = shop("book.settings")
        return shop("book.update_settings", version=now["version"], default_printed_note=text)

    assert shop("book.settings")["default_printed_note"] == ""
    before = default("Pay to Example Bank\né")
    shop.reopen()
    assert shop("book.settings") == before
    customer, vendor = shop.customer(), shop.vendor()
    first = shop.draft(customer, "1.00")
    assert first["printed_note"] == "Pay to Example Bank\né" and first["notes"] == ""
    assert shop.draft(customer, "1.00", printed_note="")["printed_note"] == ""
    assert shop.draft(customer, "1.00", printed_note="Mine")["printed_note"] == "Mine"
    assert shop.draft(customer, "1.00", credit_note=True)["printed_note"] == ""
    assert shop.bill(vendor, "1.00")["printed_note"] == ""
    assert shop("invoices.duplicate", id=first["id"], credit_note=True)["printed_note"] == ""
    refused("stale", "version", shop, "book.update_settings", version="old", default_printed_note="x")
    refused("invalid", "default_printed_note", shop, "book.update_settings",
            version=before["version"], default_printed_note=5)
    # A copy, so a later change of the default leaves earlier invoices alone.
    assert default("")["default_printed_note"] == ""
    assert shop.again(first) == first and shop.draft(customer, "1.00")["printed_note"] == ""


def test_printed_note_works_beside_every_other_module():
    """Modules that call the same engine function share one declaration of its arguments. So
    load them all, in both orders."""
    code = """
import importlib, pkgutil, sys
import web.engine
names = sorted("web.engine." + m.name for m in pkgutil.iter_modules(web.engine.__path__))
native = [name for name in names if ".native_" in name]
assert len(native) > 1
rest = [name for name in names if name.split(".")[2].startswith(("ops_", "planning"))]
for name in (native if sys.argv[1] == "up" else native[::-1]) + rest:
    importlib.import_module(name)
from web.engine import native_business as nb
from gnucash import gnucash_core_c as c, Session, SessionOpenMode
with Session("xml://" + sys.argv[2], SessionOpenMode.SESSION_NEW_STORE) as session:
    document = c.gncInvoiceCreate(session.book.instance)
    c.gncInvoiceBeginEdit(document)
    for text in ("Pay here", ""):
        nb.set_slot(document, "gncweb-printed-note", text)
        assert nb.get_slot(document, "gncweb-printed-note") == text
    c.gncInvoiceCommitEdit(document)
"""
    for order in ("up", "down"):
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([sys.executable, "-c", code, order, f"{folder}/b.gnucash"], check=True)


def test_print_data(shop):
    terms = shop("terms.create", name="N30", description="Net 30 days", due_days=30)
    customer = shop.customer(terms_id=terms["id"],
                             tax_table_id=shop.tax(("Tax", "8.25", "percent")))
    posted = shop.invoice(customer, "10.00")
    found = shop("invoices.print_data", id=posted["id"])
    assert found["document"] == posted and found["owner"] == shop("customers.get", id=customer["id"])
    assert found["terms"] == "Net 30 days" and found["company"]["name"] == ""
    refused("not_found", None, shop, "bills.print_data", id=posted["id"])


@pytest.mark.parametrize("line, field", [
    ({"price": None}, "price"), ({"price": 5}, "price"), ({"price": "1e3"}, "price"),
    ({"price": "1.0000001"}, "price"), ({"quantity": "x"}, "quantity"),
    ({"quantity": "999999999", "price": "999999999"}, ""),
    ({"account": "Receivable"}, "account_id"), ({"account_id": "f" * 32}, "account_id"),
    ({"taxable": True}, "tax_table_id"), ({"taxable": "yes"}, "taxable"),
    ({"tax_table_id": "f" * 32}, "tax_table_id"), ({"discount": "101"}, "discount"),
    ({"discount": "-1"}, "discount"), ({"discount_type": "half"}, "discount_type"),
    ({"discount_how": "never"}, "discount_how"), ({"date": "2026-02-30"}, "date"),
    ({"id": "f" * 32}, "id"), ({"colour": "red"}, "")])
def test_bad_lines_change_nothing(shop, line, field):
    customer = shop.customer()
    draft = shop.draft(customer, "10.00")
    if "account" in line:
        line = {"account_id": shop.id[line["account"]]}
    bad = {"account_id": shop.id["Sales"], "price": "1.00"} | line
    at = f"lines.1.{field}" if field else "lines.1"
    good = draft["lines"][0]
    refused("invalid", at, shop, "invoices.update", id=draft["id"], version=draft["version"],
            lines=[good | {"price": "99.00"}, bad])
    assert shop.again(draft) == draft
    refused("invalid", at, shop.draft, customer, "1.00", bad)
    assert len(shop("invoices.list")["items"]) == 1


def test_bills_refuse_discounts(shop):
    message = refused("invalid", "lines.0.discount", shop.draft, shop.vendor(),
                      {"price": "5.00", "discount": "10"}, kind="bills")
    assert "no discounts" in message


def test_duplicate_and_delete(shop):
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "8.25", "percent")))
    first = shop.invoice(customer, {"price": "33.33", "quantity": "3", "discount": "10"},
                         reference="PO 7")
    copy = shop("invoices.duplicate", id=first["id"], date_opened="2026-03-01")
    assert copy["status"] == "draft" and copy["number"] == "000002"
    assert copy["total"] == first["total"] and copy["reference"] == "PO 7"
    assert copy["lines"][0]["date"] == "2026-03-01"
    refused("conflict", None, shop, "invoices.delete", id=first["id"], version=first["version"])
    shop("invoices.delete", id=copy["id"], version=copy["version"])
    refused("not_found", None, shop, "invoices.get", id=copy["id"])
    shop.reopen()
    assert [d["id"] for d in shop("invoices.list")["items"]] == [first["id"]]


def test_account_used_by_a_draft_cannot_be_deleted(shop):
    shop.draft(shop.customer(), "10.00")
    sales = shop("accounts.get", id=shop.id["Sales"])
    refused("conflict", None, shop, "accounts.delete", id=sales["id"], version=sales["version"])


# Posting and unposting

def test_posted_document_is_locked_until_unposted(shop):
    customer = shop.customer()
    posted = shop.invoice(customer, "10.00")
    refused("conflict", None, shop, "invoices.update", id=posted["id"],
            version=posted["version"], notes="x")
    refused("conflict", None, shop.post, posted)
    transaction = shop("transactions.get", id=posted["transaction_id"])
    arguments = {"id": transaction["id"], "version": transaction["version"]}
    refused("conflict", None, shop, "transactions.delete", **arguments)
    refused("conflict", None, shop, "transactions.void", reason="x", **arguments)
    refused("conflict", None, shop, "transactions.update", description="x", **arguments)
    draft = shop.unpost(posted)
    assert draft["status"] == "draft" and draft["transaction_id"] is None
    assert shop("transactions.list")["items"] == []
    assert set(shop.balances().values()) == {"0.00"}
    changed = shop("invoices.update", id=draft["id"], version=draft["version"],
                   lines=[draft["lines"][0] | {"price": "12.00"}])
    assert shop.post(changed)["total"] == shop.balance("Receivable") == "12.00"


def test_posting_checks(shop):
    customer = shop.customer()
    empty = shop.draft(customer)
    refused("invalid", "lines", shop.post, empty)
    refused("invalid", "lines", shop.post, shop.draft(customer, {"price": "5", "quantity": "-1"}))
    draft = shop.draft(customer, "10.00")
    refused("invalid", "due_date", shop.post, draft, due_date="2026-01-09")
    refused("invalid", "account_id", shop.post, draft, account_id=shop.id["Payable"])
    refused("invalid", "date", shop.post, draft, date="soon")
    second = shop("accounts.create", name="Second", type="RECEIVABLE")
    refused("invalid", "account_id", shop.post, draft)  # two to choose from now
    assert shop.post(draft, account_id=second["id"])["posted_account_id"] == second["id"]
    shop.unpost(draft)
    shop("accounts.delete", id=second["id"], version=shop(
        "accounts.get", id=second["id"])["version"])
    assert shop.again(draft)["status"] == "draft"


def test_unposting_a_paid_document_is_refused(shop):
    customer = shop.customer()
    posted = shop.invoice(customer, "10.00")
    payment = shop.pay(customer, "4.00", posted)
    assert "Undo them first" in refused("conflict", None, shop.unpost, posted)
    assert shop.again(posted)["status"] == "overdue"
    shop.undo(payment)
    assert shop.unpost(posted)["status"] == "draft"


# Payments

def test_statuses(shop):
    customer = shop.customer()
    draft = shop.draft(customer, "100.00")
    posted = shop.post(draft, due_date=FUTURE)
    assert posted["status"] == "open"
    first = shop.pay(customer, "40.00", posted, number="1001", memo="Cheque")
    assert first["documents"][0]["amount"] == "40.00" and first["unused"] == "0.00"
    now = shop.again(posted)
    assert (now["status"], now["balance"]) == ("partly_paid", "60.00")
    assert [(a["kind"], a["amount"], a["number"]) for a in now["applied"]] == [
        ("payment", "40.00", "1001")]
    assert now["version"] == posted["version"]  # paying it is not editing it
    shop.pay(customer, "60.00", posted)
    assert shop.again(posted)["status"] == "paid"
    late = shop.invoice(customer, "5.00", due_date="2026-01-11")
    assert late["status"] == "overdue"
    for status, wanted in (("paid", posted), ("overdue", late)):
        assert [d["id"] for d in shop("invoices.list", status=status)["items"]] == [wanted["id"]]
    assert shop.balance("Bank") == "100.00" and shop.balance("Receivable") == "5.00"


def test_one_payment_for_several_invoices(shop):
    customer = shop.customer()
    a, b, d = (shop.invoice(customer, price) for price in ("100.00", "50.00", "25.00"))
    payment = shop.pay(customer, "160.00", a, b, {"id": d["id"], "amount": "10.00"})
    assert {x["id"]: x["amount"] for x in payment["documents"]} == {
        a["id"]: "100.00", b["id"]: "50.00", d["id"]: "10.00"}
    assert [shop.again(x)["balance"] for x in (a, b, d)] == ["0.00", "0.00", "15.00"]
    assert len(shop("payments.list")["items"]) == 1
    assert shop.balance("Bank") == "160.00"
    shop.undo(payment)
    assert [shop.again(x)["balance"] for x in (a, b, d)] == ["100.00", "50.00", "25.00"]
    assert shop.balance("Bank") == "0.00"


def test_overpayment_becomes_credit(shop):
    customer = shop.customer()
    first = shop.invoice(customer, "97.41")
    payment = shop.pay(customer, "200.00", first)
    assert (payment["unused"], shop.again(first)["status"]) == ("102.59", "paid")
    items = shop("customers.open_items", id=customer["id"])
    assert items["owner"]["unused_credit"] == "102.59"
    assert [(x["kind"], x["id"], x["available"]) for x in items["credits"]] == [
        ("payment", payment["id"], "102.59")]
    second = shop.invoice(customer, "150.00", date="2026-02-02")
    used = shop("invoices.apply_credit", id=second["id"])
    assert (used["balance"], used["applied"][0]["amount"]) == ("47.41", "102.59")
    refused("conflict", None, shop, "invoices.apply_credit", id=second["id"])
    # Take it off again. The money stays, as credit.
    payment = shop.again(payment)
    freed = shop("payments.unapply", id=payment["id"], version=payment["version"],
                 document_id=second["id"])
    assert (freed["unused"], shop.again(second)["balance"]) == ("102.59", "150.00")
    assert shop.balance("Bank") == "200.00"
    freed = shop("payments.unapply", id=payment["id"], version=freed["version"],
                 document_id=first["id"])
    assert (freed["unused"], freed["documents"]) == ("200.00", [])
    assert shop.unpost(first)["status"] == "draft"


def test_prepayment_used_when_posting(shop):
    customer = shop.customer()
    early = shop.pay(customer, "30.00", date="2026-01-02")
    another = shop.pay(customer, "50.00", date="2026-01-03")
    assert early["unused"] == "30.00"
    posted = shop.post(shop.draft(customer, "70.00"), apply_credit=True)
    assert posted["status"] == "paid" and len(posted["applied"]) == 2
    assert (shop.again(early)["unused"], shop.again(another)["unused"]) == ("0.00", "10.00")


def test_chosen_credit_only(shop):
    customer = shop.customer()
    first, second = shop.pay(customer, "30.00"), shop.pay(customer, "50.00")
    posted = shop.invoice(customer, "40.00")
    refused("invalid", "credit_ids.0", shop, "invoices.apply_credit", id=posted["id"],
            credit_ids=["f" * 32])
    refused("invalid", "credit_ids", shop, "invoices.apply_credit", id=posted["id"],
            credit_ids=[])
    shop("invoices.apply_credit", id=posted["id"], credit_ids=[second["id"]])
    assert (shop.again(first)["unused"], shop.again(second)["unused"]) == ("30.00", "10.00")


def test_refund_of_an_overpayment(shop):
    customer = shop.customer()
    a, b = shop.pay(customer, "50.00"), shop.pay(customer, "20.00", date="2026-02-02")
    refused("invalid", "amount", shop.pay, customer, "70.01", refund=True)
    refund = shop.pay(customer, "60.00", refund=True, date="2026-02-03")
    assert (refund["kind"], refund["amount"], refund["unused"]) == ("refund", "60.00", "0.00")
    assert (shop.again(a)["unused"], shop.again(b)["unused"]) == ("0.00", "10.00")
    assert shop.balance("Bank") == "10.00"
    assert "Undo the refund first" in refused("conflict", None, shop.undo, a)
    shop.undo(refund)
    assert (shop.again(a)["unused"], shop.again(b)["unused"]) == ("50.00", "20.00")
    shop.undo(a)
    shop.undo(b)
    assert shop("customers.open_items", id=customer["id"])["credits"] == []


def test_vendor_bill_and_payments(shop):
    vendor = shop.vendor(tax_table_id=shop.tax(("Tax", "10", "percent")))
    posted = shop.bill(vendor, {"price": "200.00", "taxable": False}, "100.00")
    assert (posted["total"], posted["balance"]) == ("310.00", "310.00")
    assert shop.balance("Payable") == "-310.00" and shop.balance("Rent") == "300.00"
    payment = shop.pay(vendor, "400.00", posted)
    assert (payment["owner_kind"], payment["unused"]) == ("vendor", "90.00")
    assert shop.balance("Bank") == "-400.00" and shop.balance("Payable") == "90.00"
    assert shop.again(posted)["status"] == "paid"
    refund = shop.pay(vendor, "90.00", refund=True)
    assert refund["kind"] == "refund" and shop.balance("Bank") == "-310.00"
    assert shop("vendors.get", id=vendor["id"])["unused_credit"] == "0.00"


def test_payment_checks(shop):
    customer, other = shop.customer(), shop.customer("Other")
    posted, draft = shop.invoice(customer, "10.00"), shop.draft(customer, "10.00")
    theirs = shop.invoice(other, "10.00")
    credit = shop.invoice(customer, "3.00", credit_note=True)
    before = snapshot(shop)
    for field, amount, documents, extra in (
            ("amount", "0", [], {}), ("amount", "-5.00", [], {}), ("amount", "5.001", [], {}),
            ("documents.0.id", "5.00", [draft], {}), ("documents.0.id", "5.00", [theirs], {}),
            ("documents.1.id", "5.00", [posted, posted], {}),
            ("documents.0.id", "5.00", [credit], {}),
            ("documents.0.id", "5.00", [posted], {"refund": True}),
            ("documents.0.id", "5.00", [{"id": 5}], {}),
            ("documents.0.amount", "50.00", [{"id": posted["id"], "amount": "10.01"}], {}),
            ("amount", "5.00", [{"id": posted["id"], "amount": "6.00"}], {}),
            ("amount", "3.01", [credit], {"refund": True}),
            ("account_id", "5.00", [], {"account": "Payable"}),
            ("date", "5.00", [], {"date": "x"})):
        extra = {"date": "2026-02-01"} | extra
        account = shop.id[extra.pop("account", "Bank")]
        refused("invalid", field, shop, "payments.create", owner_id=customer["id"],
                amount=amount, account_id=account, documents=[
                    d if "kind" not in d else {"id": d["id"]} for d in documents], **extra)
    refused("invalid", "owner_id", shop, "payments.create", owner_id="f" * 32, amount="1.00",
            date="2026-02-01", account_id=shop.id["Bank"])
    assert snapshot(shop) == before


def test_payment_transaction_is_protected(shop):
    customer = shop.customer()
    payment = shop.pay(customer, "10.00", shop.invoice(customer, "10.00"))
    transaction = shop("transactions.get", id=payment["id"])
    for op, extra in (("delete", {}), ("void", {"reason": "x"}), ("update", {"num": "x"})):
        refused("conflict", None, shop, f"transactions.{op}", id=transaction["id"],
                version=transaction["version"], **extra)
    bank = next(s for s in shop.book.transaction(payment["id"]).GetSplitList()
                if s.GetAccount().GetName() == "Bank")
    bank.SetReconcile("y")
    refused("conflict", "confirm_reconciled", shop.undo, payment)
    shop.undo(payment, confirm_reconciled=True)
    assert shop.balance("Bank") == "0.00"


def test_payment_in_another_currency(shop):
    euro = shop("accounts.create", name="Euro bank", type="BANK", currency="EUR")
    customer = shop.customer()
    a, b = shop.invoice(customer, "100.00"), shop.invoice(customer, "33.33")
    arguments = {"owner_id": customer["id"], "date": "2026-02-01", "amount": "140.00",
                 "account_id": euro["id"], "documents": [{"id": a["id"]}, {"id": b["id"]}]}
    refused("invalid", "transfer_amount", shop, "payments.create", **arguments)
    made = shop("payments.create", transfer_amount="121.37", **arguments)
    assert (made["transfer_amount"], made["transfer_currency"], made["unused"]) == (
        "121.37", "EUR", "6.67")
    assert shop("accounts.get", id=euro["id"])["balance"] == "121.37"
    assert shop.again(a)["status"] == shop.again(b)["status"] == "paid"


# Credit notes

def test_credit_note_against_an_invoice(shop):
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "8.25", "percent")))
    posted = shop.invoice(customer, {"price": "33.33", "quantity": "3"})
    note = shop("invoices.duplicate", id=posted["id"], credit_note=True,
                date_opened="2026-01-15")
    assert note["credit_note"] and note["reference"] == posted["number"]
    assert note["lines"][0]["quantity"] == "3" and note["total"] == posted["total"] == "108.24"
    part = shop("invoices.update", id=note["id"], version=note["version"],
                lines=[note["lines"][0] | {"quantity": "1"}])
    credit = shop.post(part, date="2026-01-15")
    assert (credit["status"], credit["balance"], credit["total"]) == ("credit", "36.08", "36.08")
    assert shop.balance("Receivable") == "72.16" and shop.balance("Sales") == "-66.66"
    assert shop.balance("Tax") == "-5.50"
    used = shop("invoices.apply_credit", id=posted["id"])
    assert used["balance"] == "72.16"
    link = used["applied"][0]
    assert (link["kind"], link["amount"], link["documents"][0]["id"]) == (
        "credit", "36.08", credit["id"])
    assert shop.again(credit)["status"] == "paid"
    assert shop.balance("Receivable") == "72.16"  # moving credit moves no money
    refused("conflict", None, shop.unpost, credit)
    refused("conflict", None, shop.unpost, posted)
    undone = shop("payments.get", id=link["transaction_id"])
    assert (undone["kind"], undone["amount"]) == ("credit", "36.08")
    shop.undo(undone)
    assert (shop.again(posted)["balance"], shop.again(credit)["status"]) == ("108.24", "credit")
    assert shop.unpost(credit)["status"] == "draft"


def test_credit_note_larger_than_the_invoice(shop):
    customer = shop.customer()
    a, b = shop.invoice(customer, "10.00"), shop.invoice(customer, "15.00")
    note = shop.invoice(customer, "40.00", credit_note=True)
    shop("invoices.apply_credit", id=a["id"])
    shop("invoices.apply_credit", id=b["id"])
    assert shop.again(note)["balance"] == "15.00"
    refund = shop.pay(customer, "15.00", note, refund=True)
    assert refund["documents"][0]["amount"] == "15.00"
    assert shop.again(note)["status"] == "paid" and shop.balance("Bank") == "-15.00"
    assert shop.balance("Receivable") == "0.00"
    shop.undo(refund)
    assert shop.again(note)["balance"] == "15.00"


@pytest.mark.parametrize("how", ["before_tax", "same_time", "after_tax"])
def test_credit_note_takes_a_fixed_discount_off(shop, how):
    """The engine alone would add it: a 44.00 invoice was credited with 66.00."""
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "10", "percent")))
    posted = shop.invoice(customer, {"price": "50.00", "discount": "10", "discount_how": how,
                                     "discount_type": "amount"})
    note = shop("invoices.duplicate", id=posted["id"], credit_note=True)
    for name in ("subtotal", "tax", "total"):
        assert note[name] == posted[name]
    assert (note["lines"][0]["discount"], note["lines"][0]["quantity"]) == ("10", "1")
    # What was read can be sent back.
    assert shop("invoices.update", id=note["id"], version=note["version"],
                lines=note["lines"]) == note
    shop.post(note)
    assert set(shop.balances().values()) == {"0.00"}


def test_credit_note_cannot_use_a_fixed_tax(shop):
    """The engine would charge it a second time instead of giving it back."""
    table = shop.tax(("Tax", "10", "percent"), ("County", "1.25", "amount"))
    for kind, owner in (("invoices", shop.customer()), ("bills", shop.vendor())):
        line = {"price": "50.00", "taxable": True, "tax_table_id": table}
        posted = shop.invoice(owner, line, kind=kind)
        assert posted["total"] == "56.25"
        refused("invalid", "lines.0.tax_table_id", shop, f"{kind}.duplicate", id=posted["id"],
                credit_note=True)
        shop.draft(owner, line | {"taxable": False}, kind=kind, credit_note=True)
    # The table can also change after the credit note was written.
    plain = shop.tax(("Tax", "10", "percent"), name="Plain")
    note = shop.draft(owner, line | {"tax_table_id": plain}, kind="bills", credit_note=True)
    shop("tax_tables.update", id=plain, version=shop("tax_tables.get", id=plain)["version"],
         entries=[{"account_id": shop.id["Tax"], "amount": "3", "type": "amount"}])
    refused("invalid", "lines.0.tax_table_id", shop.post, shop.again(note))


def test_refund_cannot_be_set_loose(shop):
    """The credit note could then be used although its money had been given back."""
    customer = shop.customer()
    note = shop.invoice(customer, "40.00", credit_note=True)
    refund = shop.pay(customer, "40.00", note, refund=True)
    refused("conflict", None, shop, "payments.unapply", id=refund["id"],
            version=refund["version"], document_id=note["id"])
    assert shop.again(note)["status"] == "paid"
    assert shop("customers.get", id=customer["id"])["unused_credit"] == "0.00"


def test_vendor_credit_note(shop):
    vendor = shop.vendor()
    posted = shop.bill(vendor, "80.00")
    note = shop.bill(vendor, "30.00", credit_note=True)
    assert note["status"] == "credit" and shop.balance("Payable") == "-50.00"
    assert shop("bills.apply_credit", id=posted["id"])["balance"] == "50.00"
    shop.pay(vendor, "50.00", posted)
    assert shop.balance("Payable") == "0.00" and shop.balance("Rent") == "50.00"


# Profit and loss, aging, activity

def test_effect_on_profit_of_each_step(shop):
    """Income and expense move when a document is posted, never when it is paid."""
    customer = shop.customer(tax_table_id=shop.tax(("Tax", "10", "percent")))
    vendor = shop.vendor()

    def profit():
        names = ("Sales", "Service", "Rent", "Supplies")
        return -sum(Decimal(shop.balance(name)) for name in names)

    draft = shop.draft(customer, "100.00")
    assert profit() == 0
    posted = shop.post(draft)
    assert profit() == 100  # without the tax
    shop.pay(customer, "110.00", posted)
    assert profit() == 100
    note = shop.invoice(customer, "20.00", credit_note=True)
    assert profit() == 80
    shop.pay(customer, "22.00", note, refund=True)
    assert profit() == 80
    owed = shop.bill(vendor, "30.00")
    assert profit() == 50
    payment = shop.pay(vendor, "45.00", owed)
    assert profit() == 50
    back = shop.bill(vendor, "5.00", credit_note=True)
    assert profit() == 55
    shop.undo(payment)
    assert profit() == 55
    shop.unpost(back)
    shop.unpost(owed)
    assert profit() == 80
    assert Decimal(shop.balance("Bank")) == 88


def test_aging(shop):
    customer, other = shop.customer("A"), shop.customer("B")
    for due, price in (("2026-06-30", "1.00"), ("2026-06-29", "2.00"), ("2026-05-31", "4.00"),
                       ("2026-05-30", "8.00"), ("2026-05-01", "16.00"), ("2026-04-30", "32.00"),
                       ("2026-04-01", "64.00"), ("2026-03-31", "128.00")):
        shop.invoice(customer, price, due_date=due)
    paid = shop.invoice(other, "10.00", due_date="2026-04-30")
    shop.pay(other, "25.00", paid, date="2026-07-15")
    shop.invoice(other, "500.00", date="2026-08-01")
    aging = shop("customers.aging", date="2026-06-30")["currencies"][0]
    first, second = aging["owners"]
    names = ("current", "days_1_30", "days_31_60", "days_61_90", "over_90", "credit", "total")
    assert [first[n] for n in names] == [
        "1.00", "6.00", "24.00", "96.00", "128.00", "0.00", "255.00"]
    # On that date the payment had not arrived and the August invoice did not exist.
    assert (second["days_61_90"], second["total"]) == ("10.00", "10.00")
    assert aging["totals"]["total"] == "265.00"
    later = shop("customers.aging", date="2026-07-31", owner_id=other["id"])["currencies"][0]
    assert (later["owners"][0]["credit"], later["totals"]["total"]) == ("-15.00", "-15.00")
    posted = shop("customers.aging", date="2026-06-30", based_on="posted")["currencies"][0]
    assert posted["owners"][0]["over_90"] == "255.00"


def test_aging_between_an_early_payment_and_its_invoice(shop):
    customer = shop.customer()
    shop.pay(customer, "40.00", shop.invoice(customer, "50.00", date="2026-05-01"),
             date="2026-01-01")
    held = shop("customers.aging", date="2026-02-01")["currencies"][0]["totals"]
    assert (held["current"], held["credit"], held["total"]) == ("0.00", "-40.00", "-40.00")
    owed = shop("customers.aging", date="2026-05-01")["currencies"][0]["totals"]
    assert (owed["current"], owed["credit"], owed["total"]) == ("10.00", "0.00", "10.00")


def test_activity(shop):
    customer = shop.customer()
    posted = shop.invoice(customer, "100.00")
    shop.invoice(customer, "30.00", credit_note=True, date="2026-01-20")
    shop("invoices.apply_credit", id=posted["id"])
    shop.pay(customer, "80.00", posted, date="2026-02-01")
    rows = shop("customers.activity", id=customer["id"])["items"]
    assert [(r["kind"], r["amount"], r["running_balance"]) for r in rows] == [
        ("payment", "-80.00", "-10.00"), ("credit_note", "-30.00", "70.00"),
        ("invoice", "100.00", "100.00")]
    page = shop("customers.activity", id=customer["id"], limit=2)
    rest = shop("customers.activity", id=customer["id"], limit=2, cursor=page["next_cursor"])
    assert page["items"] + rest["items"] == rows and rest["next_cursor"] is None


def test_paid_without_a_bill(shop):
    vendor, other = shop.vendor(name="Pat Lee"), shop.vendor(name="Pat Lee Jr")

    def spend(day, name, amount, memo="", account="Rent"):
        return shop("transactions.create", date=day, description=name, splits=[
            {"account_id": shop.id["Bank"], "value": f"-{amount}"},
            {"account_id": shop.id[account], "value": amount, "memo": memo}])["id"]
    old = spend("2025-12-30", "Pat Lee", "10.00")
    new = spend("2026-01-05", " pat lee ", "20.50", "Check 7")
    spend("2026-01-06", "Pat Lee Jr", "99.00")  # another vendor whose name holds this one
    spend("2026-01-07", "Zelle", "5.00", "Pat Lee")  # only the memo names them
    shop("transactions.create", date="2026-01-08", description="Pat Lee", splits=[
        {"account_id": shop.id["Rent"], "value": "3.00"},
        {"account_id": shop.id["Supplies"], "value": "-3.00"}])  # no money moved
    back = shop("transactions.create", date="2026-01-09", description="Pat Lee", splits=[
        {"account_id": shop.id["Bank"], "value": "0.50"},
        {"account_id": shop.id["Rent"], "value": "-0.50"}])["id"]
    shop.pay(vendor, "40.00", shop.bill(vendor, "40.00"))  # already shown under Activity
    found = shop("vendors.direct", id=vendor["id"])
    assert [(r["transaction_id"], r["amount"]) for r in found["items"]] == [
        (back, "-0.50"), (new, "20.50"), (old, "10.00")]
    assert (found["items"][1]["memo"], found["items"][1]["accounts"]) == ("Check 7", ["Rent"])
    assert found["years"] == [{"year": 2026, "total": "20.00"}, {"year": 2025, "total": "10.00"}]
    page = shop("vendors.direct", id=vendor["id"], limit=2)
    rest = shop("vendors.direct", id=vendor["id"], limit=2, cursor=page["next_cursor"])
    assert page["items"] + rest["items"] == found["items"] and rest["next_cursor"] is None
    assert page["years"] == rest["years"] == found["years"]
    assert [r["amount"] for r in shop("vendors.direct", id=other["id"])["items"]] == ["99.00"]
    customer = shop.customer("Pat Lee")
    assert shop("customers.direct", id=customer["id"])["years"][0]["total"] == "-20.00"


# Whole system

def test_random_life_of_a_business(shop):
    """Hundreds of random steps. `settled` must hold all the way, and after a restart."""
    rng = random.Random(7)
    table = shop.tax(("Tax", "8.25", "percent"))
    people = [shop.customer(f"C{n}", tax_table_id=table) for n in range(3)]
    people += [shop.vendor(f"V{n}") for n in range(2)]
    refusals = steps = 0
    for step in range(260):
        person = rng.choice(people)
        group, kind = (("customers", "invoices") if "discount" in person
                       else ("vendors", "bills"))
        documents = shop(f"{kind}.list", owner_id=person["id"], limit=1000)["items"]
        payments = shop("payments.list", owner_id=person["id"], limit=1000)["items"]
        amount = f"{rng.randint(1, 300)}.{rng.randint(0, 99):02d}"
        choice = rng.random()
        try:
            if choice < 0.35 or not documents:
                shop.invoice(person, amount, {"price": amount, "quantity": "0.5"}, kind=kind,
                             credit_note=rng.random() < 0.25)
            elif choice < 0.6:
                shop.pay(person, amount, *rng.sample(documents, rng.randint(0, min(
                    3, len(documents)))), refund=rng.random() < 0.2)
            elif choice < 0.75:
                shop(f"{kind}.apply_credit", id=rng.choice(documents)["id"])
            elif choice < 0.85 and payments:
                shop.undo(rng.choice(payments))
            elif choice < 0.92 and payments:
                payment = rng.choice(payments)
                if payment["documents"]:
                    shop("payments.unapply", id=payment["id"], version=payment["version"],
                         document_id=payment["documents"][0]["id"])
            else:
                shop.unpost(rng.choice(documents))
            steps += 1
        except OpError as error:
            assert error.code in ("invalid", "conflict")
            refusals += 1
        if step % 20 == 0:
            settled(shop)
    assert steps > 120 and refusals > 20


def test_tax_change_does_not_wait_for_the_time_zone(shop, monkeypatch):
    """The wait for the next second went by local time, and the engine keeps its own zone."""
    table = shop.tax(("Tax", "5", "percent"))
    now = shop("tax_tables.get", id=table)

    def too_long(*_):
        raise TimeoutError
    old = signal.signal(signal.SIGALRM, too_long)
    try:
        monkeypatch.setenv("TZ", "Etc/GMT+12")  # west of the zone the engine started in
        time.tzset()
        signal.alarm(10)
        entries = [now["entries"][0] | {"amount": "6"}]
        changed = shop("tax_tables.update", id=table, version=now["version"], entries=entries)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
        monkeypatch.undo()
        time.tzset()
    assert changed["entries"][0]["amount"] == "6"


def test_everything_can_be_changed_after_a_restart(shop):
    """The engine used to leave each loaded invoice line open, and so never save it again."""
    customer, vendor = shop.customer(), shop.vendor()
    posted, draft = shop.invoice(customer, "10.00", "5.00"), shop.draft(customer, "7.00")
    shop.bill(vendor, "3.00")
    shop.reopen()
    shop("accounts.create", name="New", type="EXPENSE")
    shop.pay(customer, "4.00", posted)
    shop.reopen()
    shop("invoices.update", id=draft["id"], version=draft["version"], lines=[
        draft["lines"][0] | {"price": "8.00"}])
    shop.reopen()
    assert shop.post(shop.again(draft))["total"] == "8.00"


def test_repeated_requests_make_one_object(shop):
    customer = shop.customer(request_id="customer-1")
    assert shop.customer(request_id="customer-1") == customer
    draft = shop.draft(customer, "10.00", request_id="invoice-1")
    assert shop.draft(customer, "10.00", request_id="invoice-1") == draft
    posted = shop.post(draft)
    payment = shop.pay(customer, "10.00", posted, request_id="payment-1")
    shop.reopen()
    assert shop.pay(customer, "10.00", posted, request_id="payment-1") == payment
    assert shop.balance("Bank") == "10.00"
    assert len(shop("customers.list")["items"]) == len(shop("invoices.list")["items"]) == 1


def test_numbers_with_many_people_at_once(shop, start):
    """Several people creating at the same moment through one worker, then a restart."""
    path = shop.book.path
    customer, sales = shop.customer(), shop.id["Sales"]
    shop.book.close()
    client, made, lock = start(path), [], threading.Lock()

    def person(name):
        for n in range(15):
            draft = client("invoices.create", user=name, owner_id=customer["id"],
                           lines=[{"account_id": sales, "price": "1.00"}],
                           request_id=f"{name}-{n:08d}")
            with lock:
                made.append(draft["number"])

    people = [threading.Thread(target=person, args=(f"p{n}@example.com",)) for n in range(4)]
    for thread in people:
        thread.start()
    for thread in people:
        thread.join()
    assert sorted(made) == [f"{n:06d}" for n in range(1, 61)]
    client.stop()
    client = start(path)
    assert client("invoices.create", owner_id=customer["id"])["number"] == "000061"
    client.stop()
    shop.book = Book.open(path)


@pytest.mark.parametrize("kind", ["invoices", "bills"])
def test_closed_period(shop, kind):
    def close(date):
        shop("book.update_settings", version=shop("book.settings")["version"],
             closed_through=date)
    owner = shop.customer() if kind == "invoices" else shop.vendor()
    posted = shop.invoice(owner, "100", kind=kind)
    paid = shop.invoice(owner, "100", kind=kind)
    payment = shop.pay(owner, "100", paid, date="2026-01-31")
    draft = shop.draft(owner, "50", kind=kind)
    close("2026-01-31")
    before = shop.balances()

    refused("conflict", "date", shop.post, draft, date="2026-01-31")
    refused("conflict", "date", shop.pay, owner, "100", posted, date="2026-01-31")
    refused("conflict", None, shop, f"{kind}.unpost", id=posted["id"], version=posted["version"])
    key = {"id": payment["id"], "version": payment["version"]}
    refused("conflict", None, shop, "payments.delete", **key)
    refused("conflict", None, shop, "payments.unapply", document_id=paid["id"], **key)
    assert shop.balances() == before

    # What is owed from the closed period can be paid after it.
    shop.pay(owner, "100", posted, date="2026-02-01")
    shop.post(draft, date="2026-02-01")
    close(None)
    shop("payments.delete", **key)
