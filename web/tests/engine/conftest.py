import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

# A zone whose clocks change, whatever the machine uses. The engine reads it when it loads.
os.environ["TZ"] = "America/Chicago"
time.tzset()

import pytest

from web.engine import native, registry, worker
from web.engine.book import Book, convert_to_sqlite

SAMPLE = Path(__file__).parents[3] / "doc/examples/reg_doc_example.gnucash"
registry.load_ops()


class Direct:
    """Call operations on a book opened in this process."""

    def __init__(self, book):
        self.book = book

    def __call__(self, op, user="tester", **args):
        if registry.is_write(op) or not self.book.sqlite:
            return registry.call(self.book, op, args, user)
        # Another connection's view changes as soon as anyone saves something.
        with closing(sqlite3.connect(self.book.path)) as other:
            before = other.execute("PRAGMA data_version").fetchone()
            result = registry.call(self.book, op, args, user)
            assert other.execute("PRAGMA data_version").fetchone() == before, f"{op} is not a read"
        # Left in memory, it would be saved together with the next person's change.
        assert not native.unsaved(self.book.qof), f"{op} changed something without saving it"
        return result


class Client:
    """Call operations in a real worker process. Safe to share between threads."""

    def __init__(self, path, create=False):
        self.process, self.connection = worker.start(str(path), create)
        self.ready = self.connection.recv()
        self.lock = threading.Lock()

    def raw(self, op, user="tester", **args):
        with self.lock:
            self.connection.send({"id": 7, "op": op, "args": args, "user": user})
            return self.connection.recv()

    def __call__(self, op, user="tester", **args):
        reply = self.raw(op, user, **args)
        assert reply["ok"], reply
        return reply["result"]

    def stop(self):
        if self.process.is_alive():
            self.connection.send(None)
        self.process.join(20)
        assert self.process.exitcode is not None


@pytest.fixture
def start():
    clients = []

    def make(path, create=False):
        clients.append(Client(path, create))
        return clients[-1]
    yield make
    for client in clients:
        client.process.kill()
        client.process.join()


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "sample.gnucash"
    convert_to_sqlite(SAMPLE, path)
    return path


@pytest.fixture
def call(sample):
    """Operations on a copy of GnuCash's sample book."""
    book = Book.open(sample)
    yield Direct(book)
    if book.session:
        book.close()


def ids(call):
    return {a["full_name"]: a["id"] for a in call("accounts.list")["items"]}


def purchase(accounts, **extra):
    return {"date": "2026-03-05", "description": "Office things", "splits": [
        {"account_id": accounts["Expenses:Books"], "value": "60.00"},
        {"account_id": accounts["Expenses:Cable"], "value": "40.00"},
        {"account_id": accounts["Assets:Current Assets:Checking Account"],
         "value": "-100.00"}]} | extra


def everything(call):
    """All the content of the book, for proving that nothing changed."""
    return (call("accounts.list"), call("transactions.list", limit=1000))
