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


def test_voided_splits_in_one_account(sample):
    """Their amounts become equal, so the engine orders them in another way."""
    with Book.open(sample) as book:
        call = Direct(book)
        accounts = [ids(call)[name] for name in NAMES]
        made = call("transactions.create", date="2030-01-01", splits=[
            {"account_id": accounts[0], "value": str(n)} for n in range(1, 9)] + [
            {"account_id": accounts[1], "value": "-36"}])
        call("transactions.void", id=made["id"], version=made["version"], reason="Twice")
        before = call("accounts.register", account_id=accounts[0])["items"]
    with Book.open(sample) as book:
        after = Direct(book)("accounts.register", account_id=accounts[0])["items"]
    assert [r["split_id"] for r in after] == [r["split_id"] for r in before]
