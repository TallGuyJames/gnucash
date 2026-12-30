"""Saving, reopening, locks, crashes and simultaneous users."""
import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

from web.engine.book import Book, _process_start, convert_to_sqlite
from web.engine.errors import BookLocked, EngineFault, OpError

from .conftest import SAMPLE, Direct, everything, ids, purchase

BACKUP = Path(__file__).parents[2] / "deploy" / "backup.sh"
CHECKING = "Assets:Current Assets:Checking Account"
READ_BOOK = """
import json, sys
from web.engine import registry
from web.engine.book import Book
registry.load_ops()
with Book.open(sys.argv[1], readonly=True) as book:
    print(json.dumps([registry.call(book, "accounts.list", {}),
                      registry.call(book, "transactions.list", {"limit": 1000})]))
"""


def read_in_new_process(path):
    done = subprocess.run([sys.executable, "-c", READ_BOOK, str(path)], check=True,
                          capture_output=True, text=True)
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.parametrize("kind", ["sqlite", "xml"])
def test_survives_reopening(tmp_path, kind):
    path = tmp_path / "book.gnucash"
    if kind == "sqlite":
        convert_to_sqlite(SAMPLE, path)
    else:
        shutil.copy(SAMPLE, path)
    book = Book.open(path)
    assert book.sqlite == (kind == "sqlite")
    call = Direct(book)
    accounts = ids(call)
    before = {a["id"]: a for a in call("accounts.list")["items"]}
    others = call("transactions.list")["items"]
    assert others
    made = call("transactions.create", **purchase(accounts, num="17", notes="Two\nlines"))
    book.close()

    after_accounts, after = read_in_new_process(path)
    found = {t["id"]: t for t in after["items"]}
    assert found.pop(made["id"]) == made
    assert (made["date"], made["num"], made["notes"]) == ("2026-03-05", "17", "Two\nlines")
    assert [s["value"] for s in made["splits"]] == ["60.00", "40.00", "-100.00"]
    assert found == {t["id"]: t for t in others}
    changes = {accounts["Expenses:Books"]: 60, accounts["Expenses:Cable"]: 40,
               accounts[CHECKING]: -100}
    for account in after_accounts["items"]:
        old = Decimal(before[account["id"]]["balance"])
        assert Decimal(account["balance"]) == old + changes.get(account["id"], 0)


def test_conversion_leaves_the_source_alone(tmp_path):
    source = tmp_path / "source.gnucash"
    shutil.copy(SAMPLE, source)
    digest = hashlib.sha256(source.read_bytes()).digest()
    convert_to_sqlite(source, tmp_path / "new.gnucash")
    assert hashlib.sha256(source.read_bytes()).digest() == digest
    assert sorted(p.name for p in tmp_path.iterdir() if "source" in p.name) == [source.name]
    with Book.open(source, readonly=True) as old:
        wanted = everything(Direct(old))
    with Book.open(tmp_path / "new.gnucash", readonly=True) as new:
        assert everything(Direct(new)) == wanted


@pytest.mark.parametrize("name", ["new.gnucash", "new.xml"])
def test_new_book(tmp_path, name):
    path = tmp_path / name
    with Book.create(path) as book:
        call = Direct(book)
        assets = call("accounts.create", name="Assets", type="ASSET")
        bank = call("accounts.create", name="Bank", type="BANK", parent_id=assets["id"])
        equity = call("accounts.create", name="Equity", type="EQUITY")
        call("transactions.create", date="2026-01-01", splits=[
            {"account_id": bank["id"], "value": "0.07"},
            {"account_id": equity["id"], "value": "-0.07"}])
    accounts, transactions = read_in_new_process(path)
    assert [(a["full_name"], a["balance"], a["total_balance"]) for a in accounts["items"]] == [
        ("Assets", "0.00", "0.07"), ("Assets:Bank", "0.07", "0.07"), ("Equity", "-0.07", "-0.07")]
    assert len(transactions["items"]) == 1
    with pytest.raises(FileExistsError):
        Book.create(path)


def test_writes_reach_the_file(tmp_path, start):
    """Count rows from outside, since the engine's memory can look right when a save failed."""
    path = tmp_path / "new.gnucash"
    client = start(path, create=True)
    outside = sqlite3.connect(path)

    def rows(table):
        return outside.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    empty = rows("accounts")
    bank = client("accounts.create", name="Bank", type="BANK")
    equity = client("accounts.create", name="Equity", type="EQUITY")
    made = client("transactions.create", date="2026-01-01", splits=[
        {"account_id": bank["id"], "value": "5.00"},
        {"account_id": equity["id"], "value": "-5.00"}])
    assert (rows("accounts") - empty, rows("transactions"), rows("splits")) == (2, 1, 2)
    client("transactions.delete", id=made["id"], version=made["version"])
    assert (rows("transactions"), rows("splits")) == (0, 0)
    outside.close()


def test_a_file_without_tables_is_refused(tmp_path, start):
    path = tmp_path / "hollow.gnucash"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE gnclock (Hostname varchar(255), PID int)")
    connection.commit()
    connection.close()
    with pytest.raises(ValueError):
        Book.open(path)
    ready = start(path).ready
    assert not ready["ready"] and "not a complete" in ready["error"]["message"]


@pytest.mark.parametrize("table", ["splits", "transactions"])
def test_a_book_with_a_damaged_table_is_refused(sample, table):
    """The engine opens it as a book without transactions."""
    with contextlib.closing(sqlite3.connect(sample)) as connection:
        [size] = connection.execute("PRAGMA page_size").fetchone()
        [page] = connection.execute("SELECT rootpage FROM sqlite_master WHERE name = ?",
                                    (table,)).fetchone()
    with open(sample, "r+b") as file:
        file.seek((page - 1) * size)
        file.write(b"\xff" * 100)
    for readonly in (False, True):
        with pytest.raises(EngineFault, match="could not be read"):
            Book.open(sample, readonly=readonly)
    with open(sample, "rb") as file:  # and nothing was written over it
        file.seek((page - 1) * size)
        assert file.read(100) == b"\xff" * 100


def test_simultaneous_users(sample, start):
    client = start(sample)
    accounts = ids(client)
    before = len(client("transactions.list", limit=1000)["items"])
    made, problems = [], []

    def person(number):
        try:
            for turn in range(20):
                cents = f"{number}.{turn:02d}"
                body = {"date": "2026-04-01", "description": f"{number}/{turn}", "splits": [
                    {"account_id": accounts["Expenses:Books"], "value": cents},
                    {"account_id": accounts[CHECKING], "value": f"-{cents}"}]}
                # Each request is sent twice, as a client does after a lost answer.
                for _ in range(2):
                    made.append(client("transactions.create", user=f"user{number}",
                                       request_id=f"turn-{turn}", **body)["id"])
        except BaseException as error:
            problems.append(error)
    people = [threading.Thread(target=person, args=(n,)) for n in range(1, 7)]
    [p.start() for p in people]
    [p.join() for p in people]
    client.stop()
    assert not problems and len(made) == 240 and len(set(made)) == 120

    accounts_after, after = read_in_new_process(sample)
    assert len(after["items"]) == before + 120
    descriptions = [t["description"] for t in after["items"] if "/" in t["description"]]
    assert sorted(descriptions) == sorted(f"{n}/{t}" for n in range(1, 7) for t in range(20))
    for transaction in after["items"]:
        assert sum(Decimal(s["value"]) for s in transaction["splits"]) == 0
    assert sum(Decimal(a["balance"]) for a in accounts_after["items"]) == 0
    books = next(a for a in accounts_after["items"] if a["full_name"] == "Expenses:Books")
    assert Decimal(books["balance"]) == sum(Decimal(f"{n}.{t:02d}")
                                            for n in range(1, 7) for t in range(20))


def test_second_writer_is_refused(sample, start):
    first, second = start(sample), start(sample)
    assert first.ready == {"ready": True}
    assert not second.ready["ready"] and second.ready["error"]["code"] == "unavailable"
    second.process.join(10)
    first("transactions.create", **purchase(ids(first)))
    first.stop()
    third = start(sample)
    assert third.ready == {"ready": True}


def set_lock(path, host, pid):
    """Leave the row another program would leave."""
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DELETE FROM gnclock")
        connection.execute("INSERT INTO gnclock VALUES (?, ?)", (host, pid))
    connection.close()


def lock_rows(path):
    connection = sqlite3.connect(path)
    try:
        return connection.execute("SELECT * FROM gnclock").fetchall()
    finally:
        connection.close()


@pytest.fixture
def dead_pid():
    done = subprocess.Popen(["true"])
    done.wait()
    return done.pid


def test_dead_lock_is_recovered(sample, dead_pid):
    set_lock(sample, socket.gethostname(), dead_pid)
    with Book.open(sample):
        assert lock_rows(sample) == [(socket.gethostname(), os.getpid())]
    assert lock_rows(sample) == []


def test_live_lock_is_kept(sample):
    other = subprocess.Popen(["sleep", "60"])
    try:
        set_lock(sample, socket.gethostname(), other.pid)
        with pytest.raises(BookLocked):
            Book.open(sample)
        assert lock_rows(sample) == [(socket.gethostname(), other.pid)]
    finally:
        other.kill()
        other.wait()


def test_lock_from_another_machine_is_kept(sample, dead_pid):
    set_lock(sample, "another-host", dead_pid)
    with pytest.raises(BookLocked):
        Book.open(sample)
    assert lock_rows(sample) == [("another-host", dead_pid)]


def test_lock_is_recovered_when_its_pid_was_reused(sample):
    """After a restart, the dead worker's PID may belong to something unrelated."""
    other = subprocess.Popen(["sleep", "60"])
    try:
        set_lock(sample, socket.gethostname(), other.pid)
        record = {"host": socket.gethostname(), "pid": other.pid, "start": "old-boot:1"}
        sample.with_name(sample.name + ".weblock").write_text(json.dumps(record))
        Book.open(sample).close()
    finally:
        other.kill()
        other.wait()


def test_lock_is_kept_while_the_recorded_process_lives(sample):
    other = subprocess.Popen(["sleep", "60"])
    try:
        set_lock(sample, socket.gethostname(), other.pid)
        record = {"host": socket.gethostname(), "pid": other.pid,
                  "start": _process_start(other.pid)}
        sample.with_name(sample.name + ".weblock").write_text(json.dumps(record))
        with pytest.raises(BookLocked):
            Book.open(sample)
    finally:
        other.kill()
        other.wait()


def test_worker_that_has_not_locked_the_book_yet_is_respected(sample, dead_pid):
    """Two workers starting after a crash both see a stale lock; only one may clear it."""
    set_lock(sample, socket.gethostname(), dead_pid)
    with open(f"{sample}.weblock", "a") as starting:
        fcntl.flock(starting, fcntl.LOCK_EX)
        with pytest.raises(BookLocked):
            Book.open(sample)
    assert lock_rows(sample) == [(socket.gethostname(), dead_pid)]


def test_xml_lock_is_never_broken(tmp_path):
    path = tmp_path / "book.gnucash"
    shutil.copy(SAMPLE, path)
    lock = tmp_path / "book.gnucash.LCK"
    lock.touch()
    with pytest.raises(BookLocked):
        Book.open(path)
    assert lock.exists()


def test_killed_worker_loses_nothing_it_answered(sample, start):
    client = start(sample)
    accounts = ids(client)
    before = len(client("transactions.list", limit=1000)["items"])
    answered = []

    def keep_saving():
        try:
            while True:
                answered.append(client("transactions.create", **purchase(accounts)))
        except (EOFError, OSError):
            pass
    thread = threading.Thread(target=keep_saving)
    thread.start()
    while len(answered) < 25 and thread.is_alive():
        time.sleep(0.005)
    assert thread.is_alive()
    os.kill(client.process.pid, signal.SIGKILL)
    thread.join()

    again = start(sample)
    assert again.ready == {"ready": True}
    found = {t["id"]: t for t in again("transactions.list", limit=1000)["items"]}
    assert all(found[t["id"]] == t for t in answered)
    assert len(found) - before - len(answered) in (0, 1)  # one may have been saved unanswered
    for transaction in found.values():
        assert sum(Decimal(s["value"]) for s in transaction["splits"]) == 0
        if transaction["description"] == "Office things":
            assert [s["value"] for s in transaction["splits"]] == ["60.00", "40.00", "-100.00"]
    connection = sqlite3.connect(sample)
    assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert connection.execute("SELECT count(*) FROM splits WHERE tx_guid NOT IN "
                              "(SELECT guid FROM transactions)").fetchone() == (0,)
    connection.close()


def test_repeat_after_a_crash_does_not_duplicate(sample, start):
    client = start(sample)
    accounts = ids(client)
    first = client("transactions.create", request_id="abc", **purchase(accounts))
    client.process.kill()
    client.process.join()
    again = start(sample)
    assert again("transactions.create", request_id="abc", **purchase(accounts)) == first
    other = again("transactions.create", user="someone else", request_id="abc",
                  **purchase(accounts))
    assert other["id"] != first["id"]


def test_saving_while_something_reads_the_book(sample, start):
    client = start(sample)
    reader = sqlite3.connect(sample, isolation_level=None)
    reader.execute("BEGIN")
    count = reader.execute("SELECT count(*) FROM transactions").fetchone()
    client("transactions.create", **purchase(ids(client)))
    assert reader.execute("SELECT count(*) FROM transactions").fetchone() == count
    reader.execute("COMMIT")
    assert reader.execute("SELECT count(*) FROM transactions").fetchone()[0] == count[0] + 1
    reader.close()


@pytest.mark.parametrize("op", ["transactions.create", "transactions.update",
                                "transactions.delete", "accounts.update", "accounts.create"])
def test_failed_save_is_reported_and_leaves_the_book_intact(sample, start, op):
    client = start(sample)
    accounts = ids(client)
    made = client("transactions.create", **purchase(accounts))
    account = client("accounts.get", id=accounts["Expenses:Books"])
    before = everything(client)
    args = {"transactions.create": purchase(accounts),
            "transactions.update": {"id": made["id"], "version": made["version"], "num": "9"},
            "transactions.delete": {"id": made["id"], "version": made["version"]},
            "accounts.update": {"id": account["id"], "version": account["version"], "code": "9"},
            "accounts.create": {"name": "New", "type": "ASSET"}}[op]
    blocker = sqlite3.connect(sample, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    reply = client.raw(op, **args)
    assert not reply["ok"] and reply["error"]["code"] == "engine"
    client.process.join(10)
    assert client.process.exitcode == 70
    blocker.execute("ROLLBACK")
    blocker.close()
    assert everything(start(sample)) == before


def test_an_operation_is_saved_whole_or_not_at_all(sample):
    """Dying at any point inside an operation must not leave part of it in the file."""
    program = """
import os, sys
from web.engine import registry
from web.engine.book import Book
import gnucash
registry.load_ops()
book = Book.open(sys.argv[1])
accounts = {a["full_name"]: a["id"] for a in registry.call(book, "accounts.list", {})["items"]}
@registry.op("test.die", write=True)
def die(book):
    registry._ops["transactions.create"][0](book, date="2026-01-01", description="Half", splits=[
        {"account_id": accounts["Expenses:Books"], "value": "1"},
        {"account_id": accounts["Expenses:Cable"], "value": "-1"}])
    os._exit(9)
registry.call(book, "test.die", {})
"""
    before = read_in_new_process(sample)
    assert subprocess.run([sys.executable, "-c", program, str(sample)]).returncode == 9
    with Book.open(sample) as book:
        assert list(everything(Direct(book))) == before
    connection = sqlite3.connect(sample)
    splits = connection.execute("SELECT count(*) FROM splits").fetchone()[0]
    connection.close()
    assert splits == sum(len(t["splits"]) for t in before[1]["items"])


@pytest.mark.parametrize("how", ["message", "signal", "hang up"])
def test_clean_stop_releases_the_lock(sample, start, how):
    client = start(sample)
    if how == "message":
        client.connection.send(None)
    elif how == "signal":
        client.process.terminate()
    else:
        client.connection.close()
    client.process.join(10)
    assert client.process.exitcode == 0
    assert lock_rows(sample) == []


def test_worker_refuses_xml_and_missing_books(tmp_path, start):
    shutil.copy(SAMPLE, tmp_path / "book.xml")
    assert start(tmp_path / "book.xml").ready["error"]["code"] == "unavailable"
    assert start(tmp_path / "none").ready["error"]["code"] == "unavailable"
    client = start(tmp_path / "none", create=True)
    assert client("book.info") == {"currency": "USD", "read_only": False, "account_count": 0}


def test_read_only_book(sample):
    with Book.open(sample) as writer, Book.open(sample, readonly=True) as reader:
        call = Direct(reader)
        with pytest.raises(Exception) as error:
            call("transactions.create", **purchase(ids(call)))
        assert error.value.code == "read_only"
        Direct(writer)("transactions.create", **purchase(ids(call)))


def test_no_desktop_libraries_are_loaded(sample, start):
    client = start(sample)
    client("transactions.create", **purchase(ids(client)))
    with open(f"/proc/{client.process.pid}/maps") as maps:
        loaded = maps.read().lower()
    assert "libgnc-engine" in loaded
    assert not [name for name in ("gtk", "gdk", "webkit") if name in loaded]


@pytest.mark.parametrize("op", ["transactions.create", "transactions.update",
                                "transactions.delete"])
def test_a_short_wait_for_another_writer_succeeds(sample, start, op):
    """The other program also changes the file, which SQLite would hold against an operation
    that had begun to read before it."""
    client = start(sample)
    accounts = ids(client)
    made = client("transactions.create", **purchase(accounts))
    key = {"id": made["id"], "version": made["version"]}
    args = {"transactions.create": purchase(accounts), "transactions.delete": key,
            "transactions.update": key | {"num": "9"}}[op]
    other = sqlite3.connect(sample, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    other.execute("CREATE TABLE elsewhere (x)")
    timer = threading.Timer(0.7, other.execute, ["COMMIT"])
    began = time.monotonic()
    timer.start()
    client(op, **args)
    assert time.monotonic() - began > 0.6
    timer.join()
    other.close()
    assert client("transactions.create", **purchase(accounts))["id"]
    before = everything(client)
    client.stop()
    assert client.process.exitcode == 0
    assert everything(start(sample)) == before


@pytest.mark.parametrize("restart", [False, True])
def test_repeat_after_the_object_was_deleted(sample, start, restart):
    client = start(sample)
    accounts = ids(client)
    requests = {"accounts.create": {"name": "Once", "type": "ASSET"},
                "transactions.create": purchase(accounts)}
    for op, args in requests.items():
        made = client(op, request_id="abc", **args)
        client(op.replace("create", "delete"), id=made["id"], version=made["version"])
    if restart:
        client.process.kill()
        client.process.join()
        client = start(sample)
    before = everything(client)
    for op, args in requests.items():
        error = client.raw(op, request_id="abc", **args)["error"]
        assert (error["code"], error["field"]) == ("conflict", "request_id")
        assert everything(client) == before
        client(op, request_id="new", **args)
        before = everything(client)


def test_only_the_newest_deletions_are_remembered(sample, monkeypatch):
    monkeypatch.setattr("web.engine.book._KEEP_DELETED", 2)
    with Book.open(sample) as book:
        call = Direct(book)
        for name in "abc":
            made = call("accounts.create", name=name, type="ASSET", request_id=name)
            call("accounts.delete", id=made["id"], version=made["version"])
        for name in "bc":
            with pytest.raises(OpError):
                call("accounts.create", name=name, type="ASSET", request_id=name)
        call("accounts.create", name="a", type="ASSET", request_id="a")


def test_backup_of_a_running_book_opens_on_another_machine(sample, start, tmp_path):
    """The same thing seen from the other side: here, the running server is elsewhere."""
    data = tmp_path / "data"
    data.mkdir()
    with sqlite3.connect(data / "app.db") as app:
        app.executescript("CREATE TABLE users (x); INSERT INTO users VALUES (1)")
    client = start(sample)
    client("transactions.create", **purchase(ids(client)))
    set_lock(sample, "elsewhere", os.getpid())
    done = subprocess.run([BACKUP], capture_output=True, text=True, env={
        **os.environ, "GNCWEB_BOOK": str(sample), "GNCWEB_DATA": str(data),
        "GNCWEB_BACKUPS": str(tmp_path / "backups")})
    assert done.returncode == 0, done.stderr
    assert lock_rows(sample) == [("elsewhere", os.getpid())]  # the live book keeps its lock
    [folder] = [p for p in (tmp_path / "backups").iterdir() if p.is_dir()]
    assert sorted(p.name for p in folder.iterdir()) == ["SHA256SUMS", "app.db", "book.gnucash"]
    assert subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=folder).returncode == 0
    restored = shutil.copy(folder / "book.gnucash", tmp_path / "restored.gnucash")
    assert everything(start(restored)) == everything(client)
    with sqlite3.connect(sample) as live, sqlite3.connect(tmp_path / "plain.gnucash") as plain:
        live.backup(plain)  # any other copy is still refused
    with pytest.raises(BookLocked):
        Book.open(tmp_path / "plain.gnucash")


def test_opening_and_saving_print_nothing(sample, capfd):
    """Programs that open a book print their answer, and anything else would spoil it."""
    with Book.open(sample) as book:
        for name in "abc":
            Direct(book)("accounts.create", name=name, type="BANK")
    assert capfd.readouterr() == ("", "")
