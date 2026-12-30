import pytest

from web.tests.api.conftest import book, cloudflare, settings  # noqa: F401

try:
    from web.tests.engine.conftest import Direct
except ModuleNotFoundError as error:
    if error.name != "gnucash":
        raise


@pytest.fixture
def small(tmp_path):
    """A small USD book: accounts by name, and a way to reopen it from disk."""
    pytest.importorskip("gnucash", reason="the engine is not installed; source web/env.sh")
    from web.engine.book import Book

    class Small:
        def __init__(self):
            self.path = tmp_path / "small.gnucash"
            self.call = Direct(Book.create(self.path))
            self.ids = {}
            for name, kind in (("Checking", "BANK"), ("Visa", "CREDIT"), ("Food", "EXPENSE"), ("Pay", "INCOME"),
                               ("Fees", "EXPENSE"), ("Opening", "EQUITY")):
                self.ids[name] = self.call("accounts.create", name=name, type=kind)["id"]

        def __call__(self, op, **args):
            return self.call(op, **args)

        def add(self, day, value, other="Food", description="Thing", account="Checking", **split):
            """A transaction. Returns the id of the bank account's split."""
            other_value = value[1:] if value.startswith("-") else f"-{value}"
            made = self.call("transactions.create", date=day, description=description, splits=[
                {"account_id": self.ids[account], "value": value, **split},
                {"account_id": self.ids[other], "value": other_value}])
            return next(s["id"] for s in made["splits"] if s["account_id"] == self.ids[account])

        def reopen(self):
            self.call.book.close()
            self.call = Direct(Book.open(self.path))

        def balance(self, name="Checking"):
            return self.call("accounts.get", id=self.ids[name])["balance"]

        def flags(self, name="Checking"):
            items = self.call("accounts.register", account_id=self.ids[name], order="asc", limit=1000)["items"]
            return [next(s["reconcile"] for s in item["transaction"]["splits"] if s["id"] == item["split_id"])
                    for item in items]

    made = Small()
    yield made
    if made.call.book.session:
        made.call.book.close()
