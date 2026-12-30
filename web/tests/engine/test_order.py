"""The register is in order straight away, not only after the book is opened again."""
from web.engine.book import Book

from .conftest import Direct, ids

NAMES = "Assets:Current Assets:Checking Account", "Expenses:Books"


def test_register_order(sample):
    with Book.open(sample) as book:
        call = Direct(book)
        accounts = [ids(call)[name] for name in NAMES]

        def add(date, value, **extra):
            return call("transactions.create", date=date, splits=[
                {"account_id": accounts[0], "value": value},
                {"account_id": accounts[1], "value": "-" + value}], **extra)
        first = add("2030-01-01", "1")
        add("2030-01-02", "10")
        call("transactions.update", id=first["id"], version=first["version"],
             date="2030-01-03")
        add("2030-01-02", "100")
        call("scheduled.create", name="A", frequency="once", start_date="2030-01-02",
             splits=[{"account_id": accounts[0], "value": "1000"},
                     {"account_id": accounts[1], "value": "-1000"}])
        due, = call("scheduled.due", today="2030-01-02")["items"]
        call("scheduled.process", today="2030-01-02", items=[
            {"scheduled_id": due["scheduled_id"], "date": due["date"], "action": "post"}])
        before = [call("accounts.register", account_id=a) for a in accounts]
        dates = [r["transaction"]["date"] for r in before[0]["items"]]
        assert dates == sorted(dates, reverse=True)
    with Book.open(sample) as book:
        assert [Direct(book)("accounts.register", account_id=a) for a in accounts] == before
