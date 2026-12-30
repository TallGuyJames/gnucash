import ctypes
import sqlite3
from decimal import Decimal

import pytest

from web.engine import native
from web.engine.book import Book, convert_to_sqlite
from web.engine.errors import OpError

from .conftest import Direct, ids

CHECKING = "Assets:Current Assets:Checking Account"


@pytest.fixture
def book(tmp_path):
    """An empty book with a few accounts, so that every figure is known."""
    with Book.create(tmp_path / "new.gnucash") as book:
        call = Direct(book)
        made = {}
        for name, kind, parent in (
                ("Bank", "BANK", None), ("Income", "INCOME", None), ("Sales", "INCOME", "Income"),
                ("Expenses", "EXPENSE", None), ("Office", "EXPENSE", "Expenses"),
                ("Paper", "EXPENSE", "Office"), ("Ink", "EXPENSE", "Office"),
                ("Rent", "EXPENSE", "Expenses")):
            made[name] = call("accounts.create", name=name, type=kind,
                              parent_id=made.get(parent), currency="USD")["id"]
        call.accounts = made
        yield call


def spend(call, name, date, value):
    a = call.accounts
    return call("transactions.create", date=date, splits=[
        {"account_id": a[name], "value": value},
        {"account_id": a["Bank"], "value": str(-Decimal(value))}])


def cells(call, **amounts):
    return [{"account_id": call.accounts[name], "period": period, "amount": amount}
            for name, values in amounts.items() for period, amount in enumerate(values)]


def rows(call, id):
    return {r["name"]: r for r in call("budgets.report", id=id)["items"]}


def refused(call, op, code, field=None, **args):
    with pytest.raises(OpError) as error:
        call(op, **args)
    assert (error.value.code, error.value.field) == (code, field), error.value


def test_periods(book):
    leap = book("budgets.create", name="Leap", start_date="2028-01-01", periods=3)
    assert leap["period_dates"] == [{"start": "2028-01-01", "end": "2028-01-31"},
                                    {"start": "2028-02-01", "end": "2028-02-29"},
                                    {"start": "2028-03-01", "end": "2028-03-31"}]
    assert (leap["frequency"], leap["end_date"], leap["amounts"]) == ("monthly",
                                                                      "2028-03-31", [])
    quarters = book("budgets.create", name="Quarters", start_date="2026-10-01",
                    frequency="quarterly", periods=2)
    assert [p["end"] for p in quarters["period_dates"]] == ["2026-12-31", "2027-03-31"]
    years = book("budgets.create", name="Years", start_date="2026-07-15",
                 frequency="yearly", periods=2)
    assert [p["end"] for p in years["period_dates"]] == ["2027-07-14", "2028-07-14"]


def test_actual_figures(book):
    """Each side of every month end, and both daylight-saving changes in Chicago."""
    for date, value in (("2026-02-28", "1.00"), ("2026-03-01", "10.00"),
                        ("2026-03-31", "20.00"), ("2026-04-01", "100.00"),
                        ("2026-04-30", "200.00"), ("2026-05-01", "1000.00")):
        spend(book, "Paper", date, value)
    spend(book, "Ink", "2026-03-15", "5.55")
    spend(book, "Sales", "2026-04-10", "-400.00")
    made = book("budgets.create", name="Spring", start_date="2026-03-01", periods=2)
    made = book("budgets.set_amounts", id=made["id"], version=made["version"], amounts=cells(
        book, Paper=["50", "250"], Ink=["10", None], Sales=["-300", "-300"]))
    found = rows(book, made["id"])
    # No figure for the closed accounts, and none for the bank.
    assert found.keys() == {"Income", "Sales", "Expenses", "Office", "Paper", "Ink"}
    assert found["Paper"]["periods"] == [
        {"budget": "50.00", "actual": "30.00", "difference": "20.00"},
        {"budget": "250.00", "actual": "300.00", "difference": "-50.00"}]
    assert found["Paper"]["total"] == {"budget": "300.00", "actual": "330.00",
                                       "difference": "-30.00"}
    assert found["Ink"]["periods"][1] == {"budget": None, "actual": "0.00",
                                          "difference": None}
    # Without an amount of its own, a parent adds up the accounts inside.
    for name in ("Office", "Expenses"):
        assert [(p["budget"], p["actual"]) for p in found[name]["periods"]] == [
            ("60.00", "35.55"), ("250.00", "300.00")]
    assert found["Sales"]["periods"][1] == {"budget": "-300.00", "actual": "-400.00",
                                            "difference": "100.00"}
    total, = book("budgets.report", id=made["id"])["totals"]
    assert (total["currency"], total["periods"][1], total["total"]) == (
        "USD", {"budget": "-50.00", "actual": "-100.00", "difference": "50.00"},
        {"budget": "-290.00", "actual": "-64.45", "difference": "-225.55"})
    # With one, that amount wins.
    book("budgets.set_amounts", id=made["id"], version=made["version"],
         amounts=cells(book, Office=["500"]))
    found = rows(book, made["id"])
    assert found["Expenses"]["periods"][0]["budget"] == "500.00"
    assert found["Expenses"]["periods"][1]["budget"] == "250.00"


def test_autumn_clock_change(book):
    for date in ("2026-10-31", "2026-11-01", "2026-11-30", "2026-12-01"):
        spend(book, "Rent", date, "1.00")
    made = book("budgets.create", name="Autumn", start_date="2026-10-01", periods=3)
    assert [p["actual"] for p in rows(book, made["id"])["Rent"]["periods"]] == [
        "1.00", "2.00", "1.00"]


def test_fill_from_actuals(book):
    spend(book, "Paper", "2025-01-31", "12.34")
    spend(book, "Paper", "2025-02-01", "56.78")
    spend(book, "Office", "2025-02-10", "3.00")
    spend(book, "Sales", "2025-02-28", "-900.00")
    spend(book, "Rent", "2026-01-05", "700.00")
    made = book("budgets.create", name="Plan", start_date="2026-01-01", periods=2)
    full = book("budgets.fill", id=made["id"], version=made["version"])
    assert {a["account_name"]: a["amounts"] for a in full["amounts"]} == {
        "Income:Sales": ["0.00", "-900.00"], "Expenses:Office": ["12.34", "59.78"],
        "Expenses:Office:Paper": ["12.34", "56.78"]}
    assert rows(book, made["id"])["Expenses"]["total"]["budget"] == "72.12"
    refused(book, "budgets.fill", "stale", "version", id=made["id"], version=made["version"])
    one = book("budgets.fill", id=made["id"], version=full["version"],
               from_date="2026-01-01", account_ids=[book.accounts["Rent"]])
    assert {a["account_name"]: a["amounts"] for a in one["amounts"]}["Expenses:Rent"] == [
        "700.00", "0.00"]
    refused(book, "budgets.fill", "conflict", "from_date", id=made["id"],
            version=one["version"], from_date="2001-01-01")


def test_change_copy_and_delete(book):
    made = book("budgets.create", name="A", start_date="2026-01-01", request_id="form-1")
    assert book("budgets.create", name="A", start_date="2026-01-01",
                request_id="form-1") == made
    assert made["periods"] == 12
    refused(book, "budgets.create", "conflict", "name", name="A", start_date="2026-01-01")
    full = book("budgets.set_amounts", id=made["id"], version=made["version"],
                amounts=cells(book, Rent=["700.10"] * 12))
    copied = book("budgets.copy", id=made["id"], name="B", request_id="form-2")
    assert book("budgets.copy", id=made["id"], name="B", request_id="form-2") == copied
    assert copied["amounts"] == full["amounts"] and copied["id"] != made["id"]
    changed = book("budgets.update", id=copied["id"], version=copied["version"], name="C",
                   start_date="2027-01-01", periods=3)
    assert (changed["name"], changed["end_date"]) == ("C", "2027-03-31")
    assert changed["amounts"][0]["amounts"] == ["700.10"] * 3
    longer = book("budgets.update", id=copied["id"], version=changed["version"], periods=4)
    assert longer["amounts"][0]["amounts"] == ["700.10"] * 3 + [None]
    assert book("budgets.get", id=made["id"]) == full
    refused(book, "budgets.delete", "stale", "version", id=made["id"],
            version=made["version"])
    book("budgets.delete", id=made["id"], version=full["version"])
    assert [b["name"] for b in book("budgets.list")["items"]] == ["C"]
    refused(book, "budgets.get", "not_found", id=made["id"])


def test_refusals_change_nothing(book):
    made = book("budgets.create", name="A", start_date="2026-01-01", periods=2)
    a = book.accounts
    for amounts, field in (
            ([], "amounts"), ("x", "amounts"), ([{"period": 1}], "amounts.0"),
            ([{"account_id": a["Rent"], "period": 0, "amount": "1"},
              {"account_id": a["Rent"], "period": 2, "amount": "1"}], "amounts.1.period"),
            ([{"account_id": a["Rent"], "period": 0, "amount": "1.001"}], "amounts.0.amount"),
            ([{"account_id": a["Rent"], "period": 0, "amount": 1}], "amounts.0.amount"),
            ([{"account_id": "0" * 32, "period": 0, "amount": "1"}], "amounts.0.account_id"),
            (cells(book, Rent=["1"]) * 2, "amounts.1")):
        refused(book, "budgets.set_amounts", "invalid", field, id=made["id"],
                version=made["version"], amounts=amounts)
    for bad, field in (({"name": ""}, "name"), ({"start_date": "2026-01-31"}, "start_date"),
                       ({"periods": 0}, "periods"), ({"frequency": "weekly"}, "frequency")):
        refused(book, "budgets.create", "invalid", field,
                **{"name": "B", "start_date": "2026-01-01"} | bad)
    assert book("budgets.list")["items"] == [
        {k: v for k, v in made.items() if k not in ("amounts", "period_dates")}]


def test_reopen(sample):
    with Book.open(sample) as book:
        call = Direct(book)
        a = ids(call)
        keep = call("budgets.create", name="Keep", start_date="2026-01-01", request_id="k")
        gone = call("budgets.create", name="Gone", start_date="2026-01-01")
        for made in (keep, gone):
            call("budgets.set_amounts", id=made["id"], version=made["version"], amounts=[
                {"account_id": a["Expenses:Books"], "period": p, "amount": f"{p}.05"}
                for p in range(12)])
        gone = call("budgets.get", id=gone["id"])
        call("budgets.delete", id=gone["id"], version=gone["version"])
        call("scheduled.create", name="Rent", frequency="monthly", start_date="2026-01-31",
             splits=[{"account_id": a["Expenses:Books"], "value": "1"},
                     {"account_id": a[CHECKING], "value": "-1"}])
        before = [call(op) for op in ("budgets.list", "scheduled.list")] + [
            call("budgets.get", id=keep["id"]), call("budgets.report", id=keep["id"])]
    with Book.open(sample) as book:
        call = Direct(book)
        assert [call(op) for op in ("budgets.list", "scheduled.list")] + [
            call("budgets.get", id=keep["id"]),
            call("budgets.report", id=keep["id"])] == before
    with sqlite3.connect(sample) as db:
        assert db.execute("SELECT count(*), count(DISTINCT budget_guid) FROM budget_amounts"
                          ).fetchone() == (12, 1)


def test_the_upstream_loader_accepts_the_book(sample, tmp_path):
    """Load it with nothing but the engine, then write and load it as XML."""
    import gnucash
    from gnucash import SessionOpenMode
    with Book.open(sample) as book:
        call = Direct(book)
        a = ids(call)
        made = call("budgets.create", name="Plan", start_date="2026-01-01")
        call("budgets.set_amounts", id=made["id"], version=made["version"], amounts=[
            {"account_id": a["Expenses:Books"], "period": 1, "amount": "12.50"}])
        for frequency, days in (("monthly", None), ("twice_monthly", [1, 31])):
            call("scheduled.create", name=frequency, frequency=frequency, days=days,
                 start_date="2026-01-31", splits=[
                     {"account_id": a["Expenses:Books"], "value": "12.34"},
                     {"account_id": a[CHECKING], "value": "-12.34"}])
        due = call("scheduled.due", today="2026-02-05")["items"]
        call("scheduled.process", today="2026-02-05", items=[
            {k: i[k] for k in ("scheduled_id", "date")} | {"action": "post"} for i in due])
        before = [call(op) for op in ("budgets.list", "scheduled.list", "accounts.list")]
        amounts = call("budgets.get", id=made["id"])
    session = gnucash.Session(f"sqlite3://{sample}", SessionOpenMode.SESSION_READ_ONLY)
    assert session.pop_all_errors() == ()
    session.end()
    session.destroy()

    source = gnucash.Session(f"sqlite3://{sample}", SessionOpenMode.SESSION_NORMAL_OPEN)
    xml = tmp_path / "copy.xml"
    target = gnucash.Session(f"xml://{xml}", SessionOpenMode.SESSION_NEW_STORE)
    source.swap_data(target)
    native.mark_unsaved(target.book)  # an unchanged book is not written
    target.save()
    assert target.pop_all_errors() == ()
    target.end()
    source.end()
    source.destroy()
    target.destroy()
    back = tmp_path / "back.gnucash"
    convert_to_sqlite(xml, back)
    with Book.open(back) as book:
        call = Direct(book)
        assert [call(op) for op in ("budgets.list", "scheduled.list",
                                    "accounts.list")] == before
        assert call("budgets.get", id=made["id"]) == amounts


def test_budget_from_an_older_version(tmp_path):
    """Income was stored as a positive number, and the book has no mark that says otherwise."""
    path = tmp_path / "old.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        a = {name: call("accounts.create", name=name, type=kind, currency="USD")["id"]
             for name, kind in (("Sales", "INCOME"), ("Rent", "EXPENSE"))}
        made = call("budgets.create", name="Old", start_date="2026-01-01", periods=1)
        call("budgets.set_amounts", id=made["id"], version=made["version"], amounts=[
            {"account_id": a["Sales"], "period": 0, "amount": "300"},
            {"account_id": a["Rent"], "period": 0, "amount": "700"}])
        with book.atomic():
            native._declare("gnc_features_set_unused", None, native._ptr, ctypes.c_char_p)(
                native.pointer(book.qof), b"Use natural signs in budget amounts")
    for _ in range(2):  # turned round once only
        with Book.open(path) as book:
            found = Direct(book)("budgets.get", id=made["id"])["amounts"]
            assert {row["account_name"]: row["amounts"] for row in found} == {
                "Sales": ["-300.00"], "Rent": ["700.00"]}
