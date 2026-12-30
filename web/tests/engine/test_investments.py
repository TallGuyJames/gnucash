import pytest
from gnucash import gnucash_core_c as c

from web.engine.book import Book, convert_to_sqlite
from web.engine.errors import OpError

from .conftest import Direct


def setup(call):
    call("securities.create", symbol="ACME", exchange="NASDAQ", name="Acme Inc")
    made = {}
    for name, kind, currency in (
            ("Bank", "BANK", "USD"), ("Euro", "BANK", "EUR"), ("Fees", "EXPENSE", "USD"),
            ("Gains", "INCOME", "USD"), ("Dividends", "INCOME", "USD"),
            ("Shares", "STOCK", "NASDAQ::ACME"), ("Opening", "EQUITY", "USD")):
        made[name] = call("accounts.create", name=name, type=kind, currency=currency)["id"]
    return made


@pytest.fixture
def call(tmp_path):
    with Book.create(tmp_path / "new.gnucash") as book:
        call = Direct(book)
        call.accounts = setup(call)
        yield call


def buy(call, date, shares, price=None, **extra):
    return call("investments.buy", account_id=call.accounts["Shares"], date=date,
                shares=shares, price=price, cash_account_id=call.accounts["Bank"], **extra)


def sell(call, date, shares, price=None, **extra):
    return call("investments.sell", **{
        "account_id": call.accounts["Shares"], "date": date, "shares": shares, "price": price,
        "cash_account_id": call.accounts["Bank"],
        "gain_account_id": call.accounts["Gains"]} | extra)


def split(call, date, new, old, **extra):
    return call("investments.split", account_id=call.accounts["Shares"], date=date,
                new_shares=new, old_shares=old, **extra)


def balance(call, name):
    return call("accounts.get", id=call.accounts[name])["balance"]


def holding(call):
    found, = call("investments.holdings")["items"]
    return found


def refused(call, function, code, field, *args, **extra):
    before = call("accounts.list"), call("transactions.list", limit=1000), \
        call("prices.list")
    with pytest.raises(OpError) as error:
        function(call, *args, **extra)
    assert (error.value.code, error.value.field) == (code, field), error.value
    assert (call("accounts.list"), call("transactions.list", limit=1000),
            call("prices.list")) == before


def test_first_in_first_out(call):
    """10 at 100.00 and 10 at 120.00, then 15 sold at 150.00.

    Proceeds 2250.00. Cost 10 x 100.00 + 5 x 120.00 = 1600.00. Gain 650.00.
    Left: 5 x 120.00 = 600.00.
    """
    buy(call, "2026-01-05", "10", "100")
    buy(call, "2026-02-05", "10", "120")
    sold = sell(call, "2026-03-05", "15", "150")
    assert sold["realised_gain"] == "650.00"
    # The engine divides the sale between the two purchases.
    assert sorted((s["amount"], s["value"]) for s in sold["splits"]
                  if s["account_name"] == "Shares") == [("-10.0000", "-1500.00"),
                                                        ("-5.0000", "-750.00")]
    assert balance(call, "Gains") == "-650.00"
    assert balance(call, "Bank") == "50.00"  # -1000 - 1200 + 2250
    found = holding(call)
    assert (found["quantity"], found["cost"], found["value"], found["unrealised_gain"]) == (
        "5.0000", "600.00", "750.00", "150.00")
    assert call("investments.holdings")["totals"] == [
        {"currency": "USD", "cost": "600.00", "value": "750.00", "unrealised_gain": "150.00"}]
    sale, = call("investments.gains")["items"]
    assert (sale["shares"], sale["proceeds"], sale["cost"], sale["gain"]) == (
        "15.0000", "2250.00", "1600.00", "650.00")
    # The rest at a loss: 5 x 90.00 = 450.00 against 600.00.
    assert sell(call, "2026-04-05", "5", "90")["realised_gain"] == "-150.00"
    assert balance(call, "Gains") == "-500.00"
    found = holding(call)
    assert (found["quantity"], found["cost"], found["value"]) == ("0.0000", "0.00", "0.00")


def test_rounding(call):
    """3 for 100.00 in total, sold one at a time for 40.00.

    33.33 of 100.00 (one third), then 33.34 of 66.67 (half, rounded up), then 33.33.
    """
    bought = buy(call, "2026-01-05", "3", amount="100")
    assert [s["value"] for s in bought["splits"]] == ["100.00", "-100.00"]
    assert call("prices.list")["items"][0]["price"] == "33.333333"
    gains = [sell(call, day, "1", "40")["realised_gain"]
             for day in ("2026-02-01", "2026-02-02", "2026-02-03")]
    assert gains == ["6.67", "6.66", "6.67"]
    assert balance(call, "Gains") == "-20.00"
    assert holding(call)["cost"] == "0.00"


def test_fees(call):
    a = call.accounts
    # In the cost: 10 x 10.00 + 5.00 = 105.00.
    buy(call, "2026-01-05", "10", "10", fee="5")
    assert holding(call)["cost"] == "105.00"
    # Off the proceeds: 5 x 20.00 - 4.00 = 96.00. Cost 52.50. Gain 43.50.
    assert sell(call, "2026-02-05", "5", "20", fee="4")["realised_gain"] == "43.50"
    # On its own: 5 x 20.00 = 100.00. Cost 52.50. Gain 47.50.
    sold = sell(call, "2026-03-05", "5", "20", fee="4", fee_account_id=a["Fees"])
    assert sold["realised_gain"] == "47.50"
    assert balance(call, "Fees") == "4.00"
    assert balance(call, "Bank") == "87.00"  # -105 + 96 + 96


def test_stock_split(call):
    """10 at 100.00, two for one, 10 more at 60.00, then 25 sold at 70.00.

    Proceeds 1750.00. Cost 20 at 50.00 + 5 at 60.00 = 1300.00. Gain 450.00.
    """
    buy(call, "2026-01-05", "10", "100")
    made = split(call, "2026-02-05", 2, 1)
    assert [(s["amount"], s["value"]) for s in made["splits"]] == [("10.0000", "0.00")]
    found = holding(call)
    assert (found["quantity"], found["cost"], found["price_outdated"]) == (
        "20.0000", "1000.00", True)
    buy(call, "2026-03-05", "10", "60")
    assert holding(call)["price_outdated"] is False
    assert sell(call, "2026-04-05", "25", "70")["realised_gain"] == "450.00"
    found = holding(call)
    assert (found["quantity"], found["cost"], found["value"]) == ("5.0000", "300.00",
                                                                  "350.00")


def test_stock_split_after_a_sale(call):
    """10 at 90.00, 4 sold at 100.00 (gain 40.00), three for one, 9 sold at 35.00.

    Left before: 6 costing 540.00, then 18 at 30.00. Gain 9 x 5.00 = 45.00.
    """
    buy(call, "2026-01-05", "10", "90")
    assert sell(call, "2026-02-05", "4", "100")["realised_gain"] == "40.00"
    split(call, "2026-03-05", 3, 1, price="33")
    assert holding(call)["value"] == "594.00"
    assert sell(call, "2026-04-05", "9", "35")["realised_gain"] == "45.00"
    assert (holding(call)["quantity"], holding(call)["cost"]) == ("9.0000", "270.00")


def test_reverse_split(call):
    buy(call, "2026-01-05", "100", "1")
    split(call, "2026-02-05", 1, 10)
    assert (holding(call)["quantity"], holding(call)["cost"]) == ("10.0000", "100.00")
    assert sell(call, "2026-03-05", "5", "12")["realised_gain"] == "10.00"


def test_everything_on_one_day(call):
    buy(call, "2026-03-08", "10", "10")
    split(call, "2026-03-08", 2, 1)
    buy(call, "2026-03-08", "5", "6")
    # The engine orders purchases by day, and takes the last one of a day first:
    # 5 at 6.00 and 17 at 5.00 = 115.00, sold for 22 x 7.00 = 154.00.
    assert sell(call, "2026-03-08", "22", "7")["realised_gain"] == "39.00"
    assert (holding(call)["quantity"], holding(call)["cost"]) == ("3.0000", "15.00")


def test_dividend(call):
    a = call.accounts
    buy(call, "2026-01-05", "10", "10")
    paid = call("investments.dividend", account_id=a["Shares"], date="2026-02-05",
                amount="12.34", cash_account_id=a["Bank"], income_account_id=a["Dividends"])
    assert paid["realised_gain"] is None
    assert (balance(call, "Dividends"), balance(call, "Bank")) == ("-12.34", "-87.66")
    assert (holding(call)["quantity"], holding(call)["cost"]) == ("10.0000", "100.00")
    register = call("accounts.register", account_id=a["Shares"])["items"]
    assert paid["id"] in {row["transaction"]["id"] for row in register}
    assert sell(call, "2026-03-05", "10", "11")["realised_gain"] == "10.00"


def test_repeats(call):
    first = buy(call, "2026-01-05", "10", "10", request_id="form-1")
    assert buy(call, "2026-01-05", "10", "10", request_id="form-1") == first
    sold = sell(call, "2026-02-05", "4", "12", request_id="form-2")
    assert sell(call, "2026-02-05", "4", "12", request_id="form-2") == sold
    done = split(call, "2026-03-05", 2, 1, request_id="form-3")
    assert split(call, "2026-03-05", 2, 1, request_id="form-3") == done
    assert holding(call)["quantity"] == "12.0000"


def change(call, made, op="transactions.update", **extra):
    now = call("transactions.get", id=made["id"])
    return call(op, id=made["id"], version=now["version"], **extra)


def test_deleting_a_sale_removes_the_gain(call):
    buy(call, "2026-01-05", "10", "100")
    sold = sell(call, "2026-02-05", "4", "150")
    assert balance(call, "Gains") == "-200.00"
    change(call, sold, "transactions.delete")
    assert (balance(call, "Gains"), balance(call, "Bank")) == ("0.00", "-1000.00")
    assert (holding(call)["quantity"], holding(call)["cost"]) == ("10.0000", "1000.00")
    assert len(call("transactions.list")["items"]) == 1
    assert sell(call, "2026-03-05", "10", "101")["realised_gain"] == "10.00"


def test_changes_that_would_leave_a_gain_wrong(call):
    a = call.accounts
    bought = buy(call, "2026-01-05", "10", "100")
    # Not sold yet, so anything can change.
    assert change(call, bought, date="2026-01-06")["date"] == "2026-01-06"
    first = sell(call, "2026-02-05", "4", "150")
    parted = split(call, "2026-03-05", 2, 1)
    later = buy(call, "2026-03-06", "5", "80")
    second = sell(call, "2026-04-05", "2", "90")
    gain = next(t for t in call("transactions.list", account_id=a["Gains"])["items"])
    cheaper = [s | {"value": s["value"].replace("600", "500"), "amount":
                    s["amount"].replace("600", "500")} for s in first["splits"]]
    for made, op, extra in (
            (bought, "delete", {}), (bought, "update", {"date": "2026-01-07"}),
            (bought, "void", {"reason": "x"}), (first, "delete", {}),
            (first, "update", {"splits": cheaper}), (first, "void", {"reason": "x"}),
            (parted, "delete", {}), (parted, "update", {"date": "2026-03-07"}),
            (second, "update", {"date": "2026-04-06"}), (gain, "delete", {}),
            (gain, "update", {"date": "2026-04-06"})):
        refused(call, lambda call: change(call, made, f"transactions.{op}", **extra),
                "conflict", None)
    # Words can change at any time, also when the whole transaction is sent back.
    assert change(call, first, description="Sold some",
                  splits=first["splits"])["description"] == "Sold some"
    # Last in, first out: each can go once nothing depends on it.
    for made in (second, later, parted, first, bought):
        change(call, made, "transactions.delete")
    assert call("transactions.list")["items"] == []
    assert all(balance(call, name).strip("0.") == "" for name in a)


def test_refusals_change_nothing(call):
    a = call.accounts
    buy(call, "2026-01-05", "10", "10")
    sell(call, "2026-02-05", "4", "12")
    for code, field, function, args, extra in (
            ("invalid", "shares", sell, ("2026-03-05", "6.0001", "10"), {}),
            ("invalid", "shares", sell, ("2026-03-05", "0", "10"), {}),
            ("invalid", "shares", buy, ("2026-03-05", "-1", "10"), {}),
            ("invalid", "shares", buy, ("2026-03-05", "1.00001", "10"), {}),
            ("invalid", "price", buy, ("2026-03-05", "1"), {}),
            ("invalid", "price", buy, ("2026-03-05", "1", "5"), {"amount": "5"}),
            ("invalid", "price", buy, ("2026-03-05", "1", "-5"), {}),
            ("invalid", "fee", buy, ("2026-03-05", "1", "5"), {"fee": "-1"}),
            ("invalid", "fee", sell, ("2026-03-05", "1", "5"), {"fee": "6"}),
            ("invalid", "fee_account_id", buy, ("2026-03-05", "1", "5"),
             {"fee": "1", "fee_account_id": a["Euro"]}),
            ("invalid", "gain_account_id", sell, ("2026-03-05", "1", "5"),
             {"gain_account_id": a["Bank"]}),
            ("invalid", "account_id", sell, ("2026-03-05", "1", "5"),
             {"account_id": a["Bank"]}),
            ("conflict", "date", buy, ("2026-02-04", "1", "5"), {}),
            ("conflict", "date", sell, ("2026-02-04", "1", "5"), {}),
            ("conflict", "date", split, ("2026-02-04", 2, 1), {}),
            ("invalid", "new_shares", split, ("2026-03-05", 1, 1), {}),
            ("invalid", "old_shares", split, ("2026-03-05", 2, 0), {}),
            ("conflict", "cash_account_id", sell, ("2026-03-05", "1", "5"),
             {"cash_account_id": a["Euro"], "gain_account_id": a["Euro"]})):
        if extra.get("gain_account_id") == a["Euro"]:
            extra["gain_account_id"] = call("accounts.create", name="Euro gains",
                                            type="INCOME", currency="EUR")["id"]
        refused(call, function, code, field, *args, **extra)


def test_book_with_sales_entered_elsewhere(call):
    """The same trades as in the first test, as plain transactions."""
    a = call.accounts
    for date, shares, value in (("2026-01-05", "10", "1000"), ("2026-02-05", "10", "1200"),
                                ("2026-03-05", "-15", "-2250")):
        call("transactions.create", date=date, currency="USD", splits=[
            {"account_id": a["Shares"], "amount": shares, "value": value},
            {"account_id": a["Bank"],
             "value": value[1:] if value.startswith("-") else "-" + value}])
    found = holding(call)
    assert (found["quantity"], found["cost"], found["needs_gains"]) == ("5.0000", None, True)
    assert call("investments.gains")["items"][0]["gain"] is None
    assert call("investments.holdings")["totals"][0]["cost"] is None
    refused(call, sell, "conflict", "account_id", "2026-04-05", "5", "90")
    for _ in range(2):
        done = call("investments.work_out_gains", account_id=a["Shares"],
                    gain_account_id=a["Gains"])
        assert [i["gain"] for i in done["items"]] == ["650.00"]
        assert balance(call, "Gains") == "-650.00"
    assert (holding(call)["cost"], holding(call)["needs_gains"]) == ("600.00", False)


def test_reopen(tmp_path):
    path = tmp_path / "new.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        call.accounts = accounts = setup(call)
        buy(call, "2026-01-05", "10", "100")
        split(call, "2026-02-05", 2, 1)
        sell(call, "2026-03-05", "5", "70")
        before = [call(op) for op in ("investments.holdings", "investments.gains",
                                      "transactions.list", "accounts.list", "prices.list")]
    with Book.open(path) as book:
        call = Direct(book)
        call.accounts = accounts
        assert [call(op) for op in ("investments.holdings", "investments.gains",
                                    "transactions.list", "accounts.list",
                                    "prices.list")] == before
        # Lots survive: 15 left at 50.00, sold at 40.00.
        assert sell(call, "2026-04-05", "15", "40")["realised_gain"] == "-150.00"
        assert balance(call, "Gains") == "50.00"  # -5 x 20.00 + 150.00


def test_recorded_gains_never_change(tmp_path):
    """After a stock split the engine rounds the shares of earlier trades, so working out an
    earlier sale again gives a cent more."""
    path = tmp_path / "new.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        call.accounts = accounts = setup(call)
        buy(call, "2026-01-05", "77", "88.45")
        buy(call, "2026-02-16", "31.0239", "275.98")
        sell(call, "2026-02-28", "41.0491", "212.90")
        sell(call, "2026-03-30", "5.3580", "295.23")
        before = call("investments.gains")["items"]
    with Book.open(path) as book:
        call = Direct(book)
        call.accounts = accounts
        split(call, "2026-05-29", 1, 10)
        sell(call, "2026-06-11", "6.1617", "213.70")
        assert call("investments.gains")["items"][1:] == before


def test_sold_shares_and_date_order(call):
    first = buy(call, "2026-01-05", "10", "100")
    sell(call, "2026-02-05", "4", "150")
    refused(call, lambda call: change(call, first, "transactions.delete"), "conflict", None)
    later = buy(call, "2026-03-05", "10", "100")
    refused(call, split, "conflict", "date", "2026-03-04", 2, 1)
    # The engine puts a numbered transaction after the others of its day.
    change(call, later, num="7")
    refused(call, sell, "conflict", "date", "2026-03-05", "1", "150")


def test_same_day_trades_in_the_repeated_hour(call):
    """1:30 in the morning comes twice when the clocks go back."""
    bought = buy(call, "2026-03-05", "10", "10")
    transaction = call.book.transaction(bought["id"])
    transaction.BeginEdit()  # as if entered on 7 November 2027, the second time round
    c.xaccTransSetDateEnteredSecs(transaction.instance, 1825572600)
    transaction.CommitEdit()
    assert sell(call, "2026-03-05", "4", "15")["realised_gain"] == "20.00"


def test_gains_entered_by_hand_are_not_counted_twice(call):
    a = call.accounts
    buy(call, "2026-01-05", "10", "100")
    call("transactions.create", date="2026-02-05", currency="USD", splits=[
        {"account_id": a["Shares"], "amount": "-10", "value": "-1500"},
        {"account_id": a["Bank"], "value": "1500"},
        {"account_id": a["Shares"], "amount": "0", "value": "500"},
        {"account_id": a["Gains"], "value": "-500"}])
    refused(call, lambda call: call("investments.work_out_gains", account_id=a["Shares"],
                                    gain_account_id=a["Gains"]), "conflict", "account_id")


def test_worker_restart(tmp_path, start):
    path = tmp_path / "new.gnucash"
    client = start(path, create=True)
    assert client.ready["ready"], client.ready
    client.accounts = accounts = setup(client)
    buy(client, "2026-01-05", "10", "100")
    sold = sell(client, "2026-02-05", "4", "150", request_id="form-1")
    client.process.kill()
    client.process.join()
    client = start(path)
    client.accounts = accounts
    assert sell(client, "2026-02-05", "4", "150", request_id="form-1") == sold
    assert balance(client, "Gains") == "-200.00"
    client.stop()


def test_with_trading_accounts(tmp_path):
    """The numbers of the first test and a stock split, in a book with that option on."""
    from web.engine import native
    from .test_setup import _set_option
    path = tmp_path / "trading.gnucash"
    with Book.create(path) as book:
        with book.atomic():
            _set_option(native.pointer(book.qof), b"options/Accounts/Use Trading Accounts",
                        b"t")
        call = Direct(book)
        call.accounts = setup(call)
        buy(call, "2026-01-05", "10", "100")
        buy(call, "2026-02-05", "10", "120")
        assert sell(call, "2026-03-05", "15", "150")["realised_gain"] == "650.00"
        split(call, "2026-04-05", 2, 1)
        assert (holding(call)["quantity"], holding(call)["cost"]) == ("10.0000", "600.00")
        sold = sell(call, "2026-05-05", "10", "70")
        assert sold["realised_gain"] == "100.00"
        assert balance(call, "Gains") == "-750.00"
        budget = call("budgets.create", name="Plan", start_date="2026-01-01")
        assert {r["name"] for r in call("budgets.report", id=budget["id"])["items"]} == {
            "Gains"}
        change(call, sold, "transactions.delete")
        assert balance(call, "Gains") == "-650.00"
        before = call("investments.holdings"), call("accounts.list")
    with Book.open(path) as book:
        call = Direct(book)
        assert (call("investments.holdings"), call("accounts.list")) == before


def test_returned_capital_is_not_in_the_gain(call):
    """10 bought for 1000.00, 50.00 paid back, all sold for 1200.00: 250.00 was really gained.
    The engine says 200.00, and the screens and the API say why."""
    buy(call, "2026-01-05", "10", "100")
    call("transactions.create", date="2026-02-05", currency="USD", splits=[
        {"account_id": call.accounts["Shares"], "amount": "0", "value": "-50"},
        {"account_id": call.accounts["Bank"], "value": "50"}])
    assert holding(call)["cost"] == "950.00"
    assert sell(call, "2026-03-05", "10", "120")["realised_gain"] == "200.00"
    assert holding(call)["cost"] == "-50.00"


def test_closed_period(call):
    a = call.accounts
    buy(call, "2026-01-05", "10", "100")
    call("transactions.create", date="2026-02-05", currency="USD", splits=[
        {"account_id": a["Shares"], "amount": "-5", "value": "-600"},
        {"account_id": a["Bank"], "value": "600"}])

    def close(date):
        call("book.update_settings", version=call("book.settings")["version"],
             closed_through=date)

    def gains(call):
        return call("investments.work_out_gains", account_id=a["Shares"],
                    gain_account_id=a["Gains"])

    def dividend(call):
        return call("investments.dividend", account_id=a["Shares"], date="2026-02-28",
                    amount="5", cash_account_id=a["Bank"], income_account_id=a["Dividends"])
    close("2026-02-28")
    refused(call, gains, "conflict", "account_id")
    refused(call, buy, "conflict", "date", "2026-02-28", "1", "100")
    refused(call, dividend, "conflict", "date")
    close("2026-01-31")
    assert [i["gain"] for i in gains(call)["items"]] == ["100.00"]
    close("2026-02-28")
    gains(call)  # nothing left to enter, so nothing to refuse
    refused(call, sell, "conflict", "date", "2026-02-28", "1", "100")
    refused(call, split, "conflict", "date", "2026-02-28", 2, 1)
    assert sell(call, "2026-03-01", "1", "150")["realised_gain"] == "50.00"
