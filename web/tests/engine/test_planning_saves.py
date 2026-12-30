"""Every write in planning saves all it changes, also when it is the first after a restart."""
from web.engine.book import Book

from .conftest import Direct
from .test_investments import buy, sell, setup, split


def test_each_operation_right_after_opening(tmp_path):
    """The book is opened again before each one, so no object was changed earlier."""
    path = tmp_path / "new.gnucash"
    with Book.create(path) as book:
        accounts = setup(Direct(book))

    def step(op, *args, **extra):
        with Book.open(path) as book:
            call = Direct(book)
            call.accounts = accounts
            done = op(call, *args, **extra) if callable(op) else call(op, *args, **extra)
            before = state(call)
        with Book.open(path) as book:
            assert state(Direct(book)) == before
        return done

    def state(call):
        budgets = call("budgets.list")["items"]
        return [call(op) for op in ("accounts.list", "transactions.list", "scheduled.list",
                                    "prices.list", "securities.list", "investments.holdings",
                                    "investments.gains")] + [
            call("budgets.report", id=b["id"]) for b in budgets] + [
            call("budgets.get", id=b["id"]) for b in budgets]

    def lines(value, account="Fees"):
        return [{"account_id": accounts[account], "value": value},
                {"account_id": accounts["Bank"], "value": "-" + value}]
    security = {"commodity": "NASDAQ::ACME", "currency": "USD"}
    acme = step("securities.get", id="NASDAQ::ACME")
    step("securities.update", id=acme["id"], version=acme["version"], name="Acme")
    price = step("prices.add", **security, date="2026-01-05", price="99")
    step(buy, "2026-01-05", "10", "100", fee="5")  # the price typed by hand is kept
    assert step("prices.latest", **security)["price"] == price
    step(buy, "2026-01-05", "10", "120")
    sold = step(sell, "2026-02-05", "15", "150", fee="1", fee_account_id=accounts["Fees"])
    step("investments.dividend", account_id=accounts["Shares"], date="2026-02-06", amount="3",
         cash_account_id=accounts["Bank"], income_account_id=accounts["Dividends"])
    parted = step(split, "2026-03-05", 2, 1, price="70")
    step("transactions.delete", id=parted["id"], version=parted["version"])
    step("transactions.delete", id=sold["id"], version=sold["version"])
    step("transactions.create", date="2026-04-05", currency="USD", splits=[
        {"account_id": accounts["Shares"], "amount": "-15", "value": "-1500"},
        {"account_id": accounts["Bank"], "value": "1500"}])
    for _ in range(2):
        step("investments.work_out_gains", account_id=accounts["Shares"],
             gain_account_id=accounts["Gains"])
    step("prices.delete", id=price["id"], version=price["version"])

    budget = step("budgets.create", name="Plan", start_date="2026-01-01", periods=3)
    budget = step("budgets.set_amounts", id=budget["id"], version=budget["version"], amounts=[
        {"account_id": accounts["Fees"], "period": p, "amount": "7"} for p in range(3)])
    budget = step("budgets.update", id=budget["id"], version=budget["version"], periods=2)
    budget = step("budgets.fill", id=budget["id"], version=budget["version"],
                  from_date="2026-02-01")
    other = step("budgets.copy", id=budget["id"], name="Other")
    step("budgets.delete", id=other["id"], version=other["version"])

    doomed = step("accounts.create", name="Doomed", type="EXPENSE", currency="USD")
    accounts["Doomed"] = doomed["id"]
    common = {"frequency": "daily", "start_date": "2026-02-01", "auto_create": True}
    made = [step("scheduled.create", name=name, splits=lines("1", account), **common)
            for name, account in (("Good", "Fees"), ("Bad", "Doomed"), ("Good too", "Fees"))]
    step("accounts.update", id=doomed["id"], version=doomed["version"], placeholder=True)
    # Good ones on both sides of a bad one: all of theirs are saved, and it is reported.
    done = step("scheduled.run_automatic", today="2026-02-03")
    assert (done["posted"], [p["name"] for p in done["problems"]]) == (6, ["Bad"])
    assert step("scheduled.run_automatic", today="2026-02-03")["posted"] == 0
    step("scheduled.process", today="2026-02-04", items=[
        {"scheduled_id": made[0]["id"], "date": "2026-02-04", "action": "skip"},
        {"scheduled_id": made[2]["id"], "date": "2026-02-04", "action": "post"}])
    good = step("scheduled.update", id=made[0]["id"], version=made[0]["version"],
                frequency="monthly", splits=lines("2"))
    step("scheduled.update", id=good["id"], version=good["version"], name="Good")
    for each in made[1:]:
        step("scheduled.delete", id=each["id"],
             version=step("scheduled.get", id=each["id"])["version"])
