import json
import os
import sqlite3
import stat
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from gnucash import gnucash_core_c as c

from web.engine import charts, native
from web.engine.book import Book, convert_to_sqlite
from web.engine.ops_accounts import TYPES
from web.engine.ops_setup import _set_option

from .conftest import Direct, ids
from .test_accounts import refused
from .test_storage import read_in_new_process

OURS = ("security_consulting", "travel_agency", "medical_contractor")
NEW_BOOK = Path(__file__).parents[2] / "deploy/new_book.sh"


@pytest.fixture
def empty(tmp_path):
    with Book.create(tmp_path / "book.gnucash") as book:
        yield Direct(book)


@pytest.fixture
def business(empty):
    empty("setup.apply_chart", chart="business")
    return empty


def test_list(empty):
    found = {chart["id"]: chart for chart in empty("setup.charts")["items"]}
    assert {"business", "common", *OURS} <= found.keys()
    assert not {"carloan", "full", "retiremt"} & found.keys()
    assert found["business"]["title"] == "Business Accounts"
    assert {"full_name": "Assets:Accounts Receivable",
            "type": "RECEIVABLE"} in found["business"]["accounts"]


@pytest.mark.parametrize("chart", sorted(charts.available()))
def test_apply_and_reopen(tmp_path, chart):
    path = tmp_path / "book.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        described = next(i for i in call("setup.charts")["items"] if i["id"] == chart)
        made = call("setup.apply_chart", chart=chart)["items"]
        for account in book.root.get_descendants():
            assert c.xaccAccountTypesCompatible(account.get_parent().GetType(), account.GetType())
    assert sorted((a["full_name"], a["type"]) for a in made) == sorted(
        (a["full_name"], a["type"]) for a in described["accounts"])
    assert {a["currency"] for a in made} == {"USD"}
    assert len({a["id"] for a in made}) == len({a["full_name"] for a in made}) == len(made)
    accounts, transactions = read_in_new_process(path)
    assert accounts["items"] == made and transactions["items"] == []
    outside = sqlite3.connect(path)
    # The two extra rows are the root and the root for scheduled transactions.
    assert outside.execute("SELECT count(*) FROM accounts").fetchone() == (len(made) + 2,)
    outside.close()


@pytest.mark.parametrize("chart", ["business", *OURS])
def test_business_charts_are_complete(empty, chart):
    accounts = empty("setup.apply_chart", chart=chart)["items"]
    postable = {a["type"] for a in accounts if not a["placeholder"]}
    assert {"BANK", "RECEIVABLE", "PAYABLE", "EQUITY", "INCOME", "EXPENSE"} <= postable
    opening = [a for a in empty.book.root.get_descendants() if a.GetIsOpeningBalance()]
    assert [a.get_full_name() for a in opening] == ["Equity:Opening Balances"]
    parents = {a["parent_id"] for a in accounts}
    # A group has accounts inside it. In our charts, only groups are closed to entries.
    if chart in OURS:
        assert {a["id"] for a in accounts if a["placeholder"]} == parents - {None}
        assert all(a["description"] for a in accounts)
    assert {a["type"] for a in accounts} <= TYPES.keys()


def test_another_currency(empty):
    accounts = empty("setup.apply_chart", chart="business", currency="JPY")["items"]
    assert {(a["currency"], a["balance"]) for a in accounts} == {("JPY", "0")}


@pytest.mark.parametrize("chart", ["", "../C/acctchrt_business", "carloan", None, 5])
def test_unknown_chart(empty, chart):
    refused(empty, "invalid", "setup.apply_chart", "chart", chart=chart)


def test_only_into_an_empty_book(business, call):
    refused(business, "conflict", "setup.apply_chart", chart="common")
    refused(call, "conflict", "setup.apply_chart", chart="business")
    refused(business, "invalid", "setup.apply_chart", "currency", chart="common", currency="X")


BALANCES = {"Assets:Current Assets:Checking Account": "1234.56",
            "Assets:Current Assets:Savings Account": "0.07",
            "Liabilities:Credit Card": "-99.99"}


def listed(accounts, balances=BALANCES):
    return [{"account_id": accounts[name], "amount": amount} for name, amount in balances.items()]


def test_opening_balances(tmp_path):
    path = tmp_path / "book.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        call("setup.apply_chart", chart="business")
        accounts = ids(call)
        # A renamed account is still found, because the engine marks it.
        opening = call("accounts.get", id=accounts["Equity:Opening Balances"])
        call("accounts.update", id=opening["id"], version=opening["version"], name="Start")
        request = {"date": "2026-01-01", "request_id": "r" * 200, "balances": [
            *listed(accounts), {"account_id": accounts["Expenses:Rent"], "amount": "0"}]}
        made = call("setup.opening_balances", **request)
        assert call("setup.opening_balances", **request) == made
        assert len(made["items"]) == 3
    after, transactions = read_in_new_process(path)
    balances = {a["full_name"]: a["balance"] for a in after["items"]}
    assert {name: balances[name] for name in BALANCES} == BALANCES
    assert balances["Equity:Start"] == "-1134.64"
    assert sum(Decimal(b) for b in balances.values()) == 0
    assert len(balances) == len(accounts)
    assert {t["id"]: t for t in transactions["items"]} == {t["id"]: t for t in made["items"]}
    assert {(t["date"], t["description"]) for t in made["items"]} == {
        ("2026-01-01", "Opening balance")}


def test_opening_balances_in_two_currencies(business):
    euro = business("accounts.create", name="Euro", type="BANK", currency="EUR")
    checking = ids(business)["Assets:Current Assets:Checking Account"]
    business("setup.opening_balances", date="2026-01-01", balances=[
        {"account_id": euro["id"], "amount": "5"}, {"account_id": checking, "amount": "7"}])
    found = {(a["name"], a["currency"]): a["balance"]
             for a in business("accounts.list")["items"] if a["type"] == "EQUITY"}
    assert found["Opening Balances", "USD"] == "-7.00"
    assert found["Opening Balances - EUR", "EUR"] == "-5.00"


def test_opening_balances_without_a_chart(empty):
    bank = empty("accounts.create", name="Bank", type="BANK")
    empty("setup.opening_balances", date="2026-01-01",
          balances=[{"account_id": bank["id"], "amount": "3"}])
    assert {a["name"]: a["balance"] for a in empty("accounts.list")["items"]} == {
        "Bank": "3.00", "Opening Balances": "-3.00"}


@pytest.mark.parametrize("name, amount, code, field", [
    ("Assets", "1", "invalid", "account_id"),
    ("Assets:Accounts Receivable", "1", "invalid", "account_id"),
    ("Equity:Opening Balances", "1", "invalid", "account_id"),
    ("Assets:Current Assets:Checking Account", "1", "invalid", "account_id"),
    ("Assets:Current Assets:Petty Cash", "1.005", "invalid", "amount"),
    ("Assets:Current Assets:Petty Cash", 1.5, "invalid", "amount")])
def test_one_bad_balance_stops_them_all(business, name, amount, code, field):
    accounts = ids(business)
    refused(business, code, "setup.opening_balances", f"balances.3.{field}", date="2026-01-01",
            balances=[*listed(accounts), {"account_id": accounts[name], "amount": amount}])


def test_opening_balances_are_entered_once(business):
    body = {"date": "2026-01-01", "balances": listed(ids(business))}
    refused(business, "invalid", "setup.opening_balances", "date", **body | {"date": "x"})
    refused(business, "invalid", "setup.opening_balances", "balances", date="2026-01-01",
            balances=[])
    business("setup.opening_balances", **body)
    refused(business, "conflict", "setup.opening_balances", "balances.0.account_id", **body)


def test_settings(tmp_path):
    path = tmp_path / "book.gnucash"
    company = {"name": "Example & Söhne", "address": "1 Main Street\nSpringfield",
               "phone": "555-0100", "tax_id": "00-0000000"}
    with Book.create(path) as book:
        call = Direct(book)
        first = call("book.settings")
        assert set(first["company"].values()) == {""} and first["fiscal_year_start"] == "01-01"
        saved = call("book.update_settings", version=first["version"], company=company,
                     fiscal_year_start="10-01")
        assert saved["company"] == dict.fromkeys(first["company"], "") | company
        refused(call, "stale", "book.update_settings", "version", version=first["version"],
                company={"name": "Mine"})
    with Book.open(path) as book:
        call = Direct(book)
        assert call("book.settings") == saved and saved["fiscal_year_start"] == "10-01"
        cleared = call("book.update_settings", version=saved["version"], company={"phone": ""})
        assert cleared["company"] == saved["company"] | {"phone": ""}
        for change, field in (({"company": {"color": "x"}}, "company"),
                              ({"company": {"name": 5}}, "company.name"),
                              ({"fiscal_year_start": "02-29"}, "fiscal_year_start"),
                              ({"fiscal_year_start": "13-01"}, "fiscal_year_start"),
                              ({"fiscal_year_start": None}, "fiscal_year_start")):
            refused(call, "invalid", "book.update_settings", field, version=cleared["version"],
                    **change)
            assert call("book.settings") == cleared


@pytest.mark.parametrize("start", ["01-01", "02-01", "03-01", "07-01", "12-31", "04-06"])
def test_fiscal_year_start(empty, start):
    version = empty("book.settings")["version"]
    assert empty("book.update_settings", version=version,
                 fiscal_year_start=start)["fiscal_year_start"] == start


@pytest.mark.parametrize("op", ["setup.apply_chart", "setup.opening_balances",
                                "book.update_settings"])
def test_failed_save_leaves_nothing(tmp_path, start, op):
    path = tmp_path / "book.gnucash"
    client = start(path, create=True)
    bank = None
    if op != "setup.apply_chart":
        bank = client("accounts.create", name="Bank", type="BANK")["id"]
    before = client("accounts.list"), client("book.settings")
    args = {"setup.apply_chart": {"chart": "business"},
            "setup.opening_balances": {"date": "2026-01-01", "balances": [
                {"account_id": bank, "amount": "1"}]},
            "book.update_settings": {"version": before[1]["version"],
                                     "company": {"name": "New"}}}[op]
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    reply = client.raw(op, **args)
    blocker.execute("ROLLBACK")
    blocker.close()
    assert not reply["ok"] and reply["error"]["code"] == "engine"
    client.process.join(10)
    again = start(path)
    assert (again("accounts.list"), again("book.settings")) == before


def run_new_book(*args):
    return subprocess.run(["bash", NEW_BOOK, *map(str, args)], capture_output=True, text=True)


def test_new_book_command(tmp_path):
    path = tmp_path / "my book.gnucash"
    os.umask(0o022)
    done = run_new_book(path, "--chart", "travel_agency", "--company", "Example Travel",
                        "--fiscal-year-start", "07-01")
    assert done.returncode == 0, done.stderr
    assert [p.name for p in tmp_path.iterdir()] == [path.name]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_nlink == 1
    with Book.open(path) as book:
        call = Direct(book)
        assert "Income:Commissions" in ids(call)
        assert not [name for name in ids(call) if "Client Funds" in name]  # Clients pay suppliers directly.
        assert call("book.info")["currency"] == "USD"
        settings = call("book.settings")
        assert (settings["company"]["name"], settings["fiscal_year_start"]) == (
            "Example Travel", "07-01")
    content = path.read_bytes()
    again = run_new_book(path, "--chart", "business")
    assert again.returncode != 0 and "already exists" in again.stderr
    assert path.read_bytes() == content


@pytest.mark.parametrize("options", [("--chart", "nope"), ("--chart", "business", "--currency",
                                     "ZZZ"), ("--chart", "business", "--fiscal-year-start", "x")])
def test_new_book_command_leaves_nothing_after_an_error(tmp_path, options):
    done = run_new_book(tmp_path / "book.gnucash", *options)
    assert done.returncode != 0 and "Nothing was created" in done.stderr
    assert list(tmp_path.iterdir()) == []


def test_new_book_command_lists_charts():
    done = run_new_book("--list")
    assert done.returncode == 0 and all(chart in done.stdout for chart in OURS)


def test_trading_accounts(tmp_path):
    path = tmp_path / "book.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        call("setup.apply_chart", chart="business")
        _set_option(native.pointer(book.qof), b"options/Accounts/Use Trading Accounts", b"t")
        checking = ids(call)["Assets:Current Assets:Checking Account"]
        euro = call("accounts.create", name="Euro", type="BANK", currency="EUR")["id"]

        def splits(dollars, euros):
            return [{"account_id": checking, "value": f"-{dollars}"},
                    {"account_id": euro, "value": dollars, "amount": euros}]

        def shape(transaction):
            return {s["account_name"].split(":", 1)[-1]: (s["value"], s["amount"])
                    for s in transaction["splits"]}
        made = call("transactions.create", date="2026-01-01", splits=splits("110.00", "100.00"))
        assert len(made["splits"]) == 4
        assert shape(made)["CURRENCY:EUR"] == ("-110.00", "-100.00")
        assert shape(made)["CURRENCY:USD"] == ("110.00", "110.00")
    with Book.open(path) as book:
        call = Direct(book)
        assert call("transactions.get", id=made["id"]) == made

        def edit(transaction, **changes):
            return call("transactions.update", id=transaction["id"],
                        version=transaction["version"], **changes)
        assert edit(made, num="1", splits=made["splits"])["splits"] == made["splits"]
        made = call("transactions.get", id=made["id"])
        # Sent back with old trading splits, then without any: the engine corrects them.
        changed = {checking: {"value": "-120.00", "amount": "-120.00"},
                   euro: {"value": "120.00", "amount": "90.00"}}
        made = edit(made, splits=[s | changed.get(s["account_id"], {}) for s in made["splits"]])
        assert shape(made)["CURRENCY:EUR"] == ("-120.00", "-90.00")
        made = edit(made, splits=splits("50.00", "45.00"))
        assert len(made["splits"]) == 4
        assert shape(made)["CURRENCY:EUR"] == ("-50.00", "-45.00")
        void = call("transactions.void", id=made["id"], version=made["version"], reason="x")
        assert call("transactions.unvoid", id=void["id"], version=void["version"]) == made
        accounts = {a["full_name"]: a for a in call("accounts.list")["items"]}
        trading = accounts["Trading:CURRENCY:EUR"]
        assert (trading["type"], trading["balance"]) == ("TRADING", "-45.00")
        assert accounts["Trading"]["currency"] == "USD"
        body = splits("1.00", "1.00")
        body[1]["account_id"] = trading["id"]
        refused(call, "invalid", "transactions.create", "splits.1.account_id",
                date="2026-01-01", splits=body)
        final = json.loads(json.dumps([call("accounts.list"), call("transactions.list")]))
    assert read_in_new_process(path) == final
    convert_to_sqlite(path, tmp_path / "copy.gnucash")
    assert read_in_new_process(tmp_path / "copy.gnucash") == final


@pytest.mark.parametrize("name", ["Opening Balances", "Opening Balances - USD"])
def test_opening_balances_account_that_only_groups(empty, name):
    """Found by its name, as in a book from elsewhere, since the engine has not marked it."""
    empty("accounts.create", name=name, type="EQUITY", placeholder=True)
    banks = [empty("accounts.create", name=n, type="BANK")["id"] for n in ("One", "Two")]
    refused(empty, "conflict", "setup.opening_balances", date="2026-01-01",
            balances=[{"account_id": bank, "amount": "5"} for bank in banks])


@pytest.mark.parametrize("how", ["ROLLBACK", "ABORT"])
@pytest.mark.parametrize("op, table, at", [("setup.apply_chart", "accounts", 30),
                                           ("setup.opening_balances", "transactions", 1),
                                           ("setup.opening_balances", "splits", 3)])
def test_failure_halfway_leaves_nothing(tmp_path, start, op, table, at, how):
    path = tmp_path / "book.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        args = {"chart": "business"}
        if op == "setup.opening_balances":
            call("setup.apply_chart", chart="business")
            args = {"date": "2026-01-01", "balances": listed(ids(call))}
    outside = sqlite3.connect(path)
    outside.execute(f"CREATE TRIGGER broken BEFORE INSERT ON {table} WHEN (SELECT count(*) "
                    f"FROM {table}) = {at} BEGIN SELECT RAISE({how}, 'broken'); END")
    outside.commit()

    def content():
        return [outside.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
                for t in ("accounts", "transactions", "splits", "slots")]
    before = content()
    client = start(path)
    reply = client.raw(op, **args)
    client.process.join(10)
    assert (reply["ok"], client.process.exitcode, content()) == (False, 70, before)
    outside.execute("DROP TRIGGER broken")
    assert start(path)(op, **args)["items"]
    assert content() != before
    outside.close()


def test_two_charts_at_once(tmp_path, start):
    client = start(tmp_path / "book.gnucash", create=True)
    for chart in ("business", "common"):
        client.connection.send({"id": chart, "op": "setup.apply_chart", "args": {"chart": chart}})
    first, second = client.connection.recv(), client.connection.recv()
    assert first["ok"] and second["error"]["code"] == "conflict"
    outside = sqlite3.connect(tmp_path / "book.gnucash")
    assert outside.execute("SELECT count(*) FROM accounts").fetchone() == (
        len(first["result"]["items"]) + 2,)
    outside.close()


def test_opening_balances_in_a_closed_period(business):
    accounts = ids(business)
    first, *rest = listed(accounts)
    request = {"date": "2026-01-01", "request_id": "first", "balances": [first]}
    made = business("setup.opening_balances", **request)
    business("book.update_settings", version=business("book.settings")["version"],
             closed_through="2026-01-01")
    assert business("setup.opening_balances", **request) == made  # a repeat, as after a timeout
    refused(business, "conflict", "setup.opening_balances", "date", date="2026-01-01",
            balances=rest)
