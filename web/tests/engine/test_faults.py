"""Failures in the middle of an operation, forced with triggers inside the database."""
import contextlib
import ctypes
import os
import resource
import shutil
import signal
import sqlite3
import subprocess
import sys

import gnucash
import pytest
from gnucash import gnucash_business as business

from web.engine import native, registry
from web.engine.book import Book, build, convert_to_sqlite
from web.engine.errors import EngineFault, invalid
from web.engine.rows import counts as count_file

from .conftest import SAMPLE, Direct, everything, ids, purchase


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


@pytest.mark.parametrize("missing", ["versions", "accounts", "transactions", "splits", "slots",
                                     "commodities", "prices"])
def test_a_book_that_lost_a_table_is_refused(sample, start, missing):
    """Without its splits, for example, the engine would show every balance as zero."""
    sql(sample, f"DROP TABLE {missing}")
    with pytest.raises(ValueError, match="not a complete"):
        Book.open(sample, readonly=True)
    ready = start(sample).ready
    assert not ready["ready"] and "not a complete" in ready["error"]["message"]


@pytest.mark.parametrize("damage", ["DELETE FROM books",
                                    "DELETE FROM accounts WHERE account_type = 'ROOT'"])
def test_a_book_whose_first_save_was_cut_short_is_refused(sample, damage):
    sql(sample, damage)
    with pytest.raises(ValueError, match="not a complete"):
        Book.open(sample)


def test_an_empty_file_is_refused(tmp_path, start):
    (tmp_path / "empty").touch()
    assert not start(tmp_path / "empty", create=True).ready["ready"]
    assert (tmp_path / "empty").read_bytes() == b""


@pytest.mark.parametrize("make", ["Book.create(sys.argv[2])",
                                  "convert_to_sqlite(sys.argv[1], sys.argv[2])"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_dying_while_making_a_book_leaves_none(tmp_path, start, make, when):
    program = f"""
import os, sys
from web.engine.book import Book, convert_to_sqlite
save = Book._write_all
def dying(book):
    if {when == "after"}:
        save(book)
    os._exit(9)
Book._write_all = dying
{make}
"""
    path = tmp_path / "new.gnucash"
    done = subprocess.run([sys.executable, "-c", program, str(SAMPLE), str(path)])
    assert done.returncode == 9 and not path.exists()
    client = start(path, create=True)  # so the next start is not blocked
    client("accounts.create", name="Bank", type="BANK")
    assert len(rows(path, "accounts")) == 3  # with the engine's two root accounts


def test_making_a_book_never_replaces_one(sample):
    before = sample.read_bytes()
    with pytest.raises(FileExistsError):
        with build(str(sample) + "2") as unfinished:
            for path in (unfinished, f"{sample}2"):  # another process makes one meanwhile
                shutil.copy(sample, path)
    with pytest.raises(FileExistsError):
        convert_to_sqlite(SAMPLE, sample)
    assert sample.read_bytes() == before


@pytest.mark.parametrize("forget", ["commit", "begin and commit"])
def test_a_change_that_was_never_saved_is_a_fault(sample, temporary_op, forget):
    """The answer would show the change, and a restart would lose it."""
    @temporary_op("test.forget", write=True)
    def change(book, id):
        transaction = book.transaction(id)
        if forget == "commit":
            transaction.BeginEdit()
            transaction.SetDescription("Lost")
        else:
            native._declare("qof_instance_set_dirty", None, ctypes.c_void_p)(
                native.pointer(transaction))
    with Book.open(sample) as book:
        call = Direct(book)
        made = call("transactions.create", **purchase(ids(call)))
        with pytest.raises(EngineFault, match="did not save"):
            call("test.forget", id=made["id"])


def test_an_invoice_line_changed_after_a_restart_is_saved(sample, call, temporary_op):
    """The engine leaves loaded lines open for editing, and then never saves a change to them."""
    @temporary_op("test.invoice", write=True)
    def invoice(book, text):
        made = book.qof.InvoiceLookupByID("1")
        if made is None:
            owner = business.Customer(book.qof, "1", book.default_currency(), "Someone")
            made = business.Invoice(book.qof, "1", book.default_currency(), owner)
        line = made.GetEntries()[0] if made.GetEntries() else business.Entry(book.qof, made)
        line.BeginEdit()
        line.SetDescription(text)
        line.CommitEdit()
        return {}
    call("test.invoice", text="Old")
    call.book.close()
    with Book.open(sample) as book:
        Direct(book)("accounts.create", name="Another", type="BANK")
        Direct(book)("test.invoice", text="New")
    assert "New" in rows(sample, "entries")[0]


def test_one_engine_function_cannot_be_declared_in_two_ways():
    name, ptr = "qof_instance_get_guid", ctypes.c_void_p
    function = native._declare(name, ptr, ptr)
    assert native._declare(name, ptr, ptr) is function
    for result, *args in ((None, ptr), (ptr, ctypes.c_char_p), (ptr, ptr, ptr), (ptr,)):
        with pytest.raises(TypeError, match=name):
            native._declare(name, result, *args)
    assert (function.restype, function.argtypes) == (ptr, (ptr,))


def imported(tmp_path, change):
    """Run an import in a process of its own, where `change` is done first."""
    program = f"""
import ctypes, shutil, sys
from web.engine import book, convert
convert_to_sqlite = book.convert_to_sqlite
{change}
book.convert_to_sqlite = changed
print(convert.run("import", *sys.argv[1:]))
"""
    path = tmp_path / "new.gnucash"
    done = subprocess.run([sys.executable, "-c", program, str(SAMPLE), str(path)],
                          capture_output=True, text=True)
    return done, path


def test_importing_leaves_the_finished_book_alone(tmp_path):
    """The importer once opened it again to count. When memory ran out just then, the engine
    changed the book to match the part it had read."""
    done, path = imported(tmp_path, """
def changed(source, target):
    lost = convert_to_sqlite(source, target)
    shutil.copy(target, target + ".as-saved")
    return lost""")
    assert done.stdout == "{'accounts': 64, 'transactions': 2, 'lost_dates': []}\n", done.stderr
    assert path.read_bytes() == (tmp_path / "new.gnucash.as-saved").read_bytes()


def test_importing_stops_when_there_is_no_memory_for_the_xml(tmp_path):
    """libxml2 would go on with parts missing. A size that no machine has stands for "none left"."""
    done, path = imported(tmp_path, """
def changed(source, target):
    get = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_size_t)
    get.in_dll(ctypes.CDLL("libxml2.so.2"), "xmlMalloc")(1 << 60)
    print("went on")
    return convert_to_sqlite(source, target)""")
    assert done.returncode == -signal.SIGTRAP and "went on" not in done.stdout, done
    assert "failed to allocate" in done.stderr and not path.exists()


def test_counting_a_file_agrees_with_the_engine(sample):
    with Book.open(sample) as book:
        call = Direct(book)
        accounts = ids(call)
        call("scheduled.create", name="Rent", frequency="monthly", start_date="2026-01-31",
             splits=[{"account_id": accounts["Expenses:Books"], "value": "1"},
                     {"account_id": accounts["Expenses:Cable"], "value": "-1"}])
        call("transactions.create", **purchase(accounts))
        said = call("book.counts")
    with contextlib.closing(sqlite3.connect(sample)) as connection:
        assert count_file(connection) == said == {"accounts": 64, "transactions": 3}


def content(path):
    """Everything in the book, but not the engine's lock."""
    with contextlib.closing(sqlite3.connect(path)) as connection:
        return {name: sorted(map(repr, connection.execute(f"SELECT * FROM {name}")))
                for name, in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'gnclock'")}


def test_opening_never_changes_a_book_that_it_cannot_read(tmp_path):
    """The engine "repairs" while it loads. After a failed read it repaired what it had not got:
    it made new accounts, moved splits to them and dropped the book's settings."""
    path = tmp_path / "shop.gnucash"
    with Book.create(path) as book:
        call = Direct(book)
        accounts = {name: call("accounts.create", name=name, type=kind)["id"] for name, kind in
                    {"Bank": "BANK", "Receivable": "RECEIVABLE", "Sales": "INCOME"}.items()}
        customer = call("customers.create", name="Synthetic")["id"]
        invoice = call("invoices.create", owner_id=customer, date_opened="2026-01-05",
                       lines=[{"account_id": accounts["Sales"], "price": "100"}])
        call("invoices.post", id=invoice["id"], version=invoice["version"], date="2026-01-05")
        call("payments.create", owner_id=customer, date="2026-01-06", amount="100",
             account_id=accounts["Bank"], documents=[{"id": invoice["id"]}])
    before, whole = content(path), path.read_bytes()
    size = int.from_bytes(whole[16:18], "big")
    refused = 0
    for start in range(size, len(whole), size):
        path.write_bytes(whole[:start] + b"\xff" * 100 + whole[start + 100:])
        try:
            Book.open(path).close()
        except (EngineFault, gnucash.GnuCashBackendException, sqlite3.DatabaseError):
            refused += 1
        with open(path, "r+b") as file:  # make the page good again
            file.seek(start)
            file.write(whole[start:start + 100])
        assert content(path) == before, start // size + 1
    assert refused > 10


def test_opening_changes_a_book_only_when_it_must(sample, monkeypatch):
    seen, writes = [], native.writes
    monkeypatch.setattr(native, "writes", lambda book: seen.append(writes(book)) or seen[-1])
    sql(sample, "DROP TABLE budgets; DELETE FROM versions WHERE table_name = 'budgets'")
    Book.open(sample).close()
    needed, again = seen
    assert needed == again > 0 and "budgets" in content(sample)
    seen.clear()
    before = content(sample)
    Book.open(sample).close()
    assert seen == [0] and content(sample) == before
