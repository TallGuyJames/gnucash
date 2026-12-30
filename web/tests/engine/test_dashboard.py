"""The first page's figures, on a fixed day so that months and years are known."""
import datetime
from decimal import Decimal

import pytest
from gnucash import GncNumeric, GncPrice

from web.engine import ops_dashboard

from .test_business import shop  # noqa: F401  (fixture)


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(ops_dashboard, "_today", lambda: datetime.date(2026, 3, 15))


def move(shop, date, value, to, source="Bank", **extra):  # noqa: F811
    return shop("transactions.create", date=date, description=date, splits=[
        {"account_id": shop.id[to], "value": value},
        {"account_id": shop.id[source], "value": f"-{value}"}], **extra)


def test_empty_book(shop, today):  # noqa: F811
    zero = {"income": "0.00", "expense": "0.00", "net": "0.00", "date_to": "2026-03-15"}
    assert shop("dashboard.get") == {
        "currency": "USD", "cash": "0.00", "receivables": "0.00", "receivables_overdue": "0.00",
        "payables": "0.00", "payables_overdue": "0.00",
        "customer_credit": "0.00", "vendor_credit": "0.00",
        "month": zero | {"date_from": "2026-03-01"},
        "fiscal_year": zero | {"date_from": "2026-01-01"}, "recent": []}


def test_periods_start_and_end_on_the_right_day(shop, today):  # noqa: F811
    for date, value in (("2025-12-31", "1.00"), ("2026-01-01", "2.00"), ("2026-02-28", "4.00"),
                        ("2026-03-01", "8.00"), ("2026-03-15", "16.00"),
                        ("2026-03-16", "32.00")):
        move(shop, date, value, "Rent")
    move(shop, "2026-03-02", "100.00", "Bank", "Sales")
    found = shop("dashboard.get")
    assert (found["month"]["expense"], found["month"]["income"], found["month"]["net"]) == (
        "24.00", "100.00", "76.00")
    assert (found["fiscal_year"]["expense"], found["fiscal_year"]["net"]) == ("30.00", "70.00")
    # The same balance as the list of accounts shows, later entries included.
    assert found["cash"] == shop.balance("Bank") == "37.00"
    assert [t["date"] for t in found["recent"]][:3] == ["2026-03-16", "2026-03-15", "2026-03-02"]

    settings = shop("book.settings")
    shop("book.update_settings", version=settings["version"], fiscal_year_start="07-01")
    found = shop("dashboard.get")["fiscal_year"]
    assert (found["date_from"], found["expense"]) == ("2025-07-01", "31.00")


def test_owed_and_overdue(shop, today):  # noqa: F811
    customer, vendor = shop.customer(), shop.vendor()
    late = shop.invoice(customer, "100.00", date="2026-01-10", due_date="2026-03-14")
    shop.invoice(customer, "30.00", date="2026-03-01", due_date="2026-03-15")
    shop.draft(customer, "999.00")
    shop.pay(customer, "40.00", late, date="2026-02-01")
    shop.bill(vendor, "70.00", due_date="2026-02-01")
    shop.bill(vendor, "5.00", due_date="2026-04-01")
    # Credit is money owed the other way. It does not make what is owed look smaller.
    shop.pay(customer, "15.00", date="2026-03-02")
    shop.invoice(customer, "3.00", credit_note=True)
    found = shop("dashboard.get")
    assert [found[key] for key in ("receivables", "receivables_overdue", "payables",
                                   "payables_overdue", "cash")] == [
        "90.00", "60.00", "75.00", "70.00", "55.00"]
    assert len(found["recent"]) == 7
    assert (found["customer_credit"], found["vendor_credit"]) == ("18.00", "0.00")


def test_unused_credit_explains_the_account_balance(shop, today):  # noqa: F811
    customer, vendor = shop.customer(), shop.vendor()

    def check(receivables, customer_credit, payables, vendor_credit):
        found = shop("dashboard.get")
        assert [found[key] for key in ("receivables", "customer_credit", "payables",
                                       "vendor_credit")] == [
            receivables, customer_credit, payables, vendor_credit]
        for side, owed, credit, sign in (("customers", "receivables", "customer_credit", 1),
                                         ("vendors", "payables", "vendor_credit", -1)):
            net = Decimal(found[owed]) - Decimal(found[credit])
            aging = shop(f"{side}.aging")["currencies"]
            assert net == sum(Decimal(group["totals"]["total"]) for group in aging)
            type_ = "RECEIVABLE" if sign == 1 else "PAYABLE"
            assert net == sign * sum(Decimal(a["balance"]) for a in shop("accounts.list")["items"]
                                     if a["type"] == type_)

    invoice = shop.invoice(customer, "100.00")
    shop.bill(vendor, "70.00")
    check("100.00", "0.00", "70.00", "0.00")
    shop.pay(customer, "130.00", invoice)  # 30.00 too much
    note = shop.invoice(customer, "8.00", credit_note=True)
    shop.bill(vendor, "6.00", credit_note=True)
    check("0.00", "38.00", "70.00", "6.00")
    other = shop.invoice(customer, "50.00")
    shop("invoices.apply_credit", id=other["id"],
         credit_ids=[note["id"]])
    check("42.00", "30.00", "70.00", "6.00")
    shop.reopen()
    check("42.00", "30.00", "70.00", "6.00")


def test_other_currencies_need_a_price(shop, today):  # noqa: F811
    euro = shop("accounts.create", name="Euro bank", type="BANK", currency="EUR")
    shop.id["Euro bank"] = euro["id"]
    assert shop("dashboard.get")["cash"] == "0.00"
    move(shop, "2026-03-01", "20.00", "Bank", "Sales")
    shop("transactions.create", date="2026-03-02", description="Exchange", currency="USD", splits=[
        {"account_id": euro["id"], "value": "11.00", "amount": "10.00"},
        {"account_id": shop.id["Bank"], "value": "-11.00"}])
    before = shop("dashboard.get")
    # No price: say nothing rather than leave ten euros out. The rest is still known.
    assert before["cash"] is None and before["month"]["income"] == "20.00"
    price = GncPrice(shop.book.qof)
    price.begin_edit()
    price.set_commodity(shop.book.commodity("EUR"))
    price.set_currency(shop.book.commodity("USD"))
    price.set_time64(datetime.datetime(2026, 3, 2, 12))
    price.set_value(GncNumeric(125, 100))
    price.set_typestr("last")
    price.commit_edit()
    shop.book.qof.get_price_db().add_price(price)
    assert shop("dashboard.get")["cash"] == "21.50"  # 9.00 and 10 euros at 1.25
