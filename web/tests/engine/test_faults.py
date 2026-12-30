"""Failures in the middle of an operation, forced with triggers inside the database."""
import ctypes
import os
import resource
import sqlite3

import pytest

from web.engine import native, registry
from web.engine.book import Book
from web.engine.errors import EngineFault, invalid

from .conftest import Direct, everything, ids, purchase


def rows(path, table):
    connection = sqlite3.connect(path)
    try:
        return sorted(map(str, connection.execute(f"SELECT * FROM {table}")))
    finally:
        connection.close()


def sql(path, text):
    connection = sqlite3.connect(path)
    connection.executescript(text)
    connection.close()


@pytest.fixture
def temporary_op():
    """Register an operation for one test."""
    before = dict(registry._ops)
    yield registry.op
    registry._ops.clear()
    registry._ops.update(before)


@pytest.mark.parametrize("op", ["transactions.create", "transactions.update"])
@pytest.mark.parametrize("how", ["ROLLBACK", "ABORT", "FAIL"])
def test_failure_between_two_splits(sample, start, op, how):
    """ROLLBACK is what SQLite does by itself when the disk is full or cannot be read: it ends
    the whole transaction. The engine carries on with the next split, which must not be saved."""
    client = start(sample)
    accounts = ids(client)
    made = client("transactions.create", **purchase(accounts))
    client.stop()
    count = len(rows(sample, "splits"))
    sql(sample, f"CREATE TRIGGER broken BEFORE INSERT ON splits "
                f"WHEN (SELECT count(*) FROM splits) = {count + 1} "
                f"BEGIN SELECT RAISE({how}, 'broken'); END")
    before = {table: rows(sample, table) for table in ("transactions", "splits", "slots")}
    client = start(sample)
    content = everything(client)
    body = purchase(accounts)
    if op == "transactions.update":
        body = {"id": made["id"], "version": made["version"], "splits": made["splits"] + [
            {"account_id": accounts["Expenses:Gifts"], "value": v} for v in ("1", "2", "-3")]}
    reply = client.raw(op, **body)
    assert not reply["ok"] and reply["error"]["code"] == "engine"
    client.process.join(10)
    assert client.process.exitcode == 70
    assert {table: rows(sample, table) for table in before} == before
    assert everything(start(sample)) == content


def test_failure_that_the_engine_forgets(sample, temporary_op):
    """The engine never reports that saving the book's own settings failed, and saving the
    next object clears the error."""
    sql(sample, "CREATE TRIGGER broken BEFORE INSERT ON slots WHEN NEW.name LIKE 'counters%' "
                "BEGIN SELECT RAISE(ABORT, 'broken'); END")

    increment = native._declare("qof_book_increment_and_format_counter", ctypes.c_char_p,
                                ctypes.c_void_p, ctypes.c_char_p)

    @temporary_op("test.counter", write=True)
    def counter(book):
        number = increment(native.pointer(book.qof), b"gncInvoice")
        registry._ops["accounts.create"][0](book, name="After", type="ASSET")
        return number
    before = rows(sample, "accounts")
    with Book.open(sample) as book:
        with pytest.raises(EngineFault):
            Direct(book)("test.counter")
    assert rows(sample, "accounts") == before
    sql(sample, "DROP TRIGGER broken")
    with Book.open(sample) as book:
        assert int(Direct(book)("test.counter")) == 1


def test_disk_full_at_the_last_moment(sample, temporary_op):
    """Everything went well until the operation was to be written out."""
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)

    @temporary_op("test.full", write=True)
    def full(book):
        registry._ops["accounts.create"][0](book, name="New", type="ASSET")
        size = os.path.getsize(f"{book.path}-wal")
        resource.setrlimit(resource.RLIMIT_FSIZE, (size, limits[1]))
    before = rows(sample, "accounts")
    with Book.open(sample) as book:
        try:
            with pytest.raises(EngineFault, match="Could not save"):
                Direct(book)("test.full")
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert rows(sample, "accounts") == before


def test_refusal_after_a_change_is_a_fault(sample, temporary_op):
    """The file is rolled back but memory is not, so the worker must not carry on."""
    @temporary_op("test.late", write=True)
    def late(book):
        registry._ops["accounts.create"][0](book, name="Early", type="ASSET")
        raise invalid("Too late")
    before = rows(sample, "accounts")
    with Book.open(sample) as book:
        with pytest.raises(EngineFault):
            Direct(book)("test.late")
    assert rows(sample, "accounts") == before


def test_undoing_an_inner_part_undoes_the_operation(sample, temporary_op):
    @temporary_op("test.inner", write=True)
    def inner(book):
        create = registry._ops["accounts.create"][0]
        create(book, name="Outer", type="ASSET")
        try:
            with book.atomic():
                create(book, name="Inner", type="ASSET")
                raise ValueError
        except ValueError:
            pass
    before = rows(sample, "accounts")
    with Book.open(sample) as book:
        with pytest.raises(EngineFault):
            Direct(book)("test.inner")
    assert rows(sample, "accounts") == before


def test_objects_without_a_table_of_their_own_still_save(sample, temporary_op):
    """The engine rolls back each address by itself, and keeps it with its customer."""
    from gnucash.gnucash_business import Customer

    @temporary_op("test.customer", write=True)
    def customer(book):
        made = Customer(book.qof, "7", book.currency("USD"), "Example")
        made.GetAddr().SetAddr1("1 Example Street")
    with Book.open(sample) as book:
        Direct(book)("test.customer")
    found = rows(sample, "customers")
    assert len(found) == 1 and "1 Example Street" in found[0]


def test_versions_survive_a_restart(sample, start):
    """A split that was negative for a while is listed last, but first after a restart."""
    client = start(sample)
    accounts = ids(client)

    def save(values, old=None):
        splits = [{"account_id": accounts["Expenses:Books"], "value": v} for v in values]
        if old is None:
            return client("transactions.create", date="2026-01-01", splits=splits)
        for split, now in zip(splits, order):
            split["id"] = now
        return client("transactions.update", id=old["id"], version=old["version"], splits=splits)
    made = save(["1", "2", "3", "-6"])
    order = [s["id"] for s in made["splits"]]
    old = save(["1", "2", "3", "-6"], save(["-1", "2", "5", "-6"], made))
    client.stop()
    client = start(sample)
    new = client("transactions.get", id=old["id"])
    assert [s["id"] for s in new["splits"]] != [s["id"] for s in old["splits"]]
    assert new["version"] == old["version"]


def test_the_worker_leaves_no_files_beside_the_book(sample, start):
    client = start(sample)
    client("transactions.create", **purchase(ids(client)))
    client.stop()
    assert sorted(p.name for p in sample.parent.iterdir()) == [
        sample.name, sample.name + ".weblock"]
