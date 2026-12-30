"""Opening, creating, saving and closing a book, and finding things in it."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import tempfile
import time
from pathlib import Path

import gnucash
from gnucash import GnuCashBackendException, SessionOpenMode, gnucash_core_c as c

from . import native
from .errors import BookLocked, EngineFault, OpError, conflict, invalid, not_found
from .rows import DAMAGED, count_rows

c.gnc_set_account_separator(":")  # the desktop program's default; the library's is "."
_DELETED = "gncweb-deleted"  # where the book keeps the ids of deleted objects, newest last
_KEEP_DELETED = 5000
_GUID = re.compile(r"[0-9a-f]{32}")


def is_sqlite(path):
    with open(path, "rb") as file:
        return file.read(16) == b"SQLite format 3\0"


def _process_start(pid):
    """Boot id and start tick, which together identify a process even if a PID is reused."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return f"{boot}:{stat.rsplit(')', 1)[1].split()[19]}"
    except OSError:
        return None


def _pid_exists(pid):
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (ProcessLookupError, FileNotFoundError):
        return False
    except OSError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] != "Z"  # a zombie has ended


class _WriterGuard:
    """An flock beside the book, held while it is open for writing.

    The kernel drops it when the process dies, so it cannot go stale. It also records who
    we are, which proves a book lock stale when its PID has since been given to another
    process, for example after a restart of the machine.
    """

    def __init__(self, book_path):
        self.file = open(f"{book_path}.weblock", "a+")
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.file.close()
            raise BookLocked("Another worker already has this book open.") from None
        self.file.seek(0)
        try:
            self.previous = json.loads(self.file.read())
        except ValueError:
            self.previous = {}

    def record(self):
        self._write(json.dumps({"host": socket.gethostname(), "pid": os.getpid(),
                                "start": _process_start(os.getpid())}))

    def release(self, clean):
        if clean:
            self._write("")
        self.file.close()

    def _write(self, text):
        self.file.seek(0)
        self.file.truncate()
        self.file.write(text)
        self.file.flush()

    def is_dead(self, host, pid):
        if host != socket.gethostname() or not isinstance(pid, int) or pid <= 0:
            return False
        if not _pid_exists(pid):
            return True
        # We hold the flock, so the worker that recorded itself here has ended.
        return (self.previous.get("host") == host and self.previous.get("pid") == pid
                and self.previous.get("start") is not None
                and self.previous["start"] != _process_start(pid))


def _is_complete(connection):
    """Are all the parts of a book there?

    The engine opens a file that lacks some of its tables, or whose first save was cut short,
    as if it were an empty book, and may then lose every change without a word.
    """
    tables = {name for name, in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not tables >= {"versions", "books", "commodities", "accounts", "transactions",
                      "splits", "slots"}:
        return False
    named = {name for name, in connection.execute("SELECT table_name FROM versions")}
    return named - {"Gnucash", "Gnucash-Resave"} <= tables and connection.execute(
        "SELECT count(*), count(accounts.guid) FROM books LEFT JOIN accounts "
        "ON accounts.guid = books.root_account_guid").fetchone() == (1, 1)


def _lock_holders(path):
    """Check that the book is whole, and read the engine's lock table. This only reads: the
    engine does all the writing."""
    connection = sqlite3.connect(f"{Path(path).as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        if not _is_complete(connection):
            raise ValueError("This file is not a complete GnuCash book.")
        if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'gnclock'").fetchone():
            return []
        return connection.execute("SELECT Hostname, PID FROM gnclock").fetchall()
    finally:
        connection.close()


def _is_loaded(path, qof_book):
    """Is everything in the file in memory too?"""
    connection = sqlite3.connect(f"{Path(path).as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        return all(native.count(qof_book, kind.encode()) >= rows
                   for kind, rows in count_rows(connection).items())
    except sqlite3.DatabaseError:
        return False
    finally:
        connection.close()


def _let_readers_in(path):
    """Use SQLite's write-ahead log, a setting stored in the file.

    The engine does not wait for locks: in the default mode, a report or backup reading the
    book at the wrong moment makes a save fail. With the log, readers never block it.
    """
    connection = sqlite3.connect(path, timeout=10)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
    finally:
        connection.close()


@contextlib.contextmanager
def build(path):
    """Make a book out of the way, and put it in place only when it is whole."""
    path = os.path.abspath(path)
    if os.path.lexists(path):
        raise FileExistsError(path)
    folder, name = os.path.split(path)
    with tempfile.TemporaryDirectory(dir=folder, prefix=f".{name}-") as aside:
        unfinished = os.path.join(aside, name)
        yield unfinished
        if os.path.exists(f"{unfinished}-wal"):
            raise EngineFault("The new book was not closed")
        if is_sqlite(unfinished):
            _lock_holders(unfinished)  # raises if anything is missing
        os.link(unfinished, path)  # unlike a rename, never replaces a file made meanwhile


class Book:
    """An open book. Use Book.open or Book.create, then close()."""

    def __init__(self, path, mode):
        self.path = os.path.abspath(path)
        self.readonly = mode == SessionOpenMode.SESSION_READ_ONLY
        self.user = None
        self._guid = gnucash.GUID()
        self._guard = None if self.readonly else _WriterGuard(self.path)
        try:
            creating = mode == SessionOpenMode.SESSION_NEW_STORE
            self.sqlite = (not self.path.endswith(".xml") if creating
                           else is_sqlite(self.path))
            holders = [] if creating or not self.sqlite else _lock_holders(self.path)
            if mode == SessionOpenMode.SESSION_NORMAL_OPEN and self.sqlite:
                if holders:
                    if not all(self._guard.is_dead(*holder) for holder in holders):
                        raise BookLocked("The book is open in another program.")
                    mode = SessionOpenMode.SESSION_BREAK_LOCK
                _let_readers_in(self.path)
            scheme = "sqlite3" if self.sqlite else "xml"
            self._load(f"{scheme}://{self.path}", mode, creating)
        except BaseException as error:
            if self._guard:  # keep the earlier record: it may yet prove a lock stale
                self._guard.release(clean=False)
            if (isinstance(error, GnuCashBackendException)
                    and c.ERR_BACKEND_LOCKED in error.errors):
                raise BookLocked("The book is open in another program.") from error
            raise
        if self._guard:
            self._guard.record()
        native.disable_transaction_log()  # loading turned it back on
        if self.sqlite and not creating and not native.loaded(self.qof):
            self.close()
            raise EngineFault("Could not prepare the book for writing")

    def _load(self, uri, mode, creating):
        """Open the file, and change it only if the whole book was read.

        The engine writes while it loads: tables that an older file lacks, and "repairs" of
        what it could not read. A second load that writes the same shows that the file needs it.
        """
        before = 0
        for _ in range(3):
            native.disable_transaction_log()  # or loading writes a .log file beside the book
            self.session = gnucash.Session()
            try:
                self.session.begin(uri, mode)
                if creating:
                    return
                if not self.sqlite:
                    self.session.load()
                    return
                if not native.begin_loading(self.session):
                    raise EngineFault("Could not begin a database transaction")
                self.session.load()
                self.check()
                writes = native.writes(self.qof)
                if writes < 0 or not _is_loaded(self.path, self.qof):
                    raise EngineFault(DAMAGED)
                if self.readonly or writes == before:
                    done = native.rollback if self.readonly else native.commit
                    if not done(self.qof):
                        raise EngineFault("Could not end the database transaction")
                    return
            except BaseException as error:
                self._drop()
                if (isinstance(error, GnuCashBackendException)
                        and {c.ERR_BACKEND_SERVER_ERR, c.ERR_BACKEND_MISC} & {*error.errors}):
                    raise EngineFault(DAMAGED) from error
                raise
            self._drop()
            before = writes
        raise EngineFault("The book did not read the same twice")

    def _drop(self):
        """Close the file, and keep nothing that is not yet saved."""
        session, self.session = self.session, None
        session.end()
        session.destroy()

    @classmethod
    def open(cls, path, readonly=False):
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        if readonly:
            return cls(path, SessionOpenMode.SESSION_READ_ONLY)
        book = cls(path, SessionOpenMode.SESSION_NORMAL_OPEN)
        try:
            # Budgets made by older versions have some signs reversed. The desktop program
            # fixes that, once, when it opens a book.
            with book.atomic():
                native.fix_budget_signs(book.qof)
        except BaseException:
            book.close()
            raise
        return book

    @classmethod
    def create(cls, path):
        """New empty book. SQLite unless the name ends in .xml. Never overwrites."""
        with build(path) as unfinished:
            book = cls(unfinished, SessionOpenMode.SESSION_NEW_STORE)
            book._write_all()
            book.close()
        return cls.open(path)

    @property
    def qof(self):
        return self.session.book

    @property
    def root(self):
        return self.qof.get_root_account()

    def save(self):
        """Write an XML book. A SQLite book is already saved at each change."""
        if not self.sqlite:
            self._write_all()

    def _write_all(self):
        self.qof.get_root_account()  # makes one if missing; without it nothing is written
        native.mark_unsaved(self.qof)
        try:
            self.session.save()
        except GnuCashBackendException as error:
            if c.ERR_FILEIO_BACKUP_ERROR not in error.errors:
                raise
            # XML backups are named to the second, so a second save has to wait its turn.
            time.sleep(1.1)
            self.session.save()
        self.check()

    def check(self):
        """Raise if anything could not be saved."""
        codes = [*native.take_failures(), *self.session.pop_all_errors()]
        if codes:
            names = [gnucash.gnucash_core.backend_error_dict.get(e, e) for e in codes]
            raise EngineFault(f"The engine reported {names}")

    @contextlib.contextmanager
    def atomic(self):
        """Save everything done inside, or nothing.

        After an error the file is as it was, but if the engine had already changed
        something, memory is not. That is why the worker exits after any EngineFault.
        """
        if not self.sqlite:
            yield
            self.check()
            return
        if not native.begin(self.qof):
            self.check()
            raise EngineFault("Could not begin a database transaction")
        try:
            yield
            self.check()
            if left := native.unsaved(self.qof):
                raise EngineFault(f"The operation did not save a changed object: {left}")
        except BaseException as error:
            changed = native.writes(self.qof)
            undone = native.rollback(self.qof)
            if isinstance(error, OpError) and (changed or not undone):
                raise EngineFault("An operation was refused after it had begun to save") from error
            raise
        if not native.commit(self.qof):
            native.rollback(self.qof)
            raise EngineFault("Could not save to the database")

    def close(self):
        if self.session is None:
            return
        if not self.readonly and not self.sqlite:
            self.save()
        self._drop()
        if self._guard:
            self._guard.release(clean=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # Finding things

    def _lookup(self, guid, function):
        if not isinstance(guid, str) or not _GUID.fullmatch(guid):
            return None
        c.string_to_guid(guid, self._guid.instance)
        return function(self._guid.instance, self.qof.instance)

    def find_account(self, guid):
        """The account, or None. Accounts inside scheduled transactions do not count."""
        found = self._lookup(guid, c.xaccAccountLookup)
        root = native.pointer(self.root)
        if (found is None or native.pointer(found) == root
                or native.pointer(c.gnc_account_get_root(found)) != root):
            return None
        return gnucash.Account(instance=found)

    def account(self, guid, field=None):
        found = self.find_account(guid)
        if found is None:
            raise invalid("That account does not exist.", field) if field \
                else not_found("account")
        return found

    def find_transaction(self, guid):
        found = self._lookup(guid, c.xaccTransLookup)
        if found is None or self.is_template(found):
            return None
        return gnucash.Transaction(instance=found)

    def transaction(self, guid):
        found = self.find_transaction(guid)
        if found is None:
            raise not_found("transaction")
        return found

    def is_template(self, transaction):
        """Scheduled transactions keep their pattern as transactions in a hidden tree."""
        split = c.xaccTransGetSplit(transaction, 0)
        account = split and c.xaccSplitGetAccount(split)
        return bool(account) and (native.pointer(c.gnc_account_get_root(account))
                                  != native.pointer(self.root))

    def commodity(self, name, field="currency"):
        """"USD", or "NAMESPACE::SYMBOL" for anything that is not a currency."""
        found = None
        if isinstance(name, str):
            space, _, symbol = name.rpartition("::")
            found = self.qof.get_table().lookup(space or "CURRENCY", symbol)
        if found is None:
            raise invalid("That currency is not known.", field)
        return found

    def currency(self, name, field="currency"):
        found = self.commodity(name, field)
        if not found.is_currency():
            raise invalid("Choose a currency.", field)
        return found

    def default_currency(self):
        for account in self.root.get_descendants():
            commodity = account.GetCommodity()
            if commodity is not None and commodity.is_currency():
                return commodity
        return self.currency(os.environ.get("GNCWEB_CURRENCY", "USD"))

    # Safe repeats

    def request_guid(self, operation, request_id):
        """GUID for the object a create should make, or None without a request_id.

        The id is derived from the request, so a repeat finds the first object in the book
        itself. That holds even if the worker died after saving and before answering.
        If that object has been deleted since, a repeat is refused instead of making it again.
        """
        if request_id is None:
            return None
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
            raise invalid("The request id must be 1 to 200 characters.", "request_id")
        key = json.dumps([operation, self.user, request_id])
        guid = hashlib.sha256(key.encode()).hexdigest()[:32]
        if guid in native.get_book_text(self.qof, _DELETED).split():
            raise conflict("This was already saved, and has been deleted since.", "request_id")
        return guid

    def remember_deleted(self, guid):
        """Called after every operation named *.delete, for request_guid."""
        known = native.get_book_text(self.qof, _DELETED).split()
        native.set_book_text(self.qof, _DELETED, " ".join([*known, guid][-_KEEP_DELETED:]))


def commodity_name(commodity):
    return (commodity.get_mnemonic() if commodity.is_currency()
            else commodity.get_unique_name())


def convert_to_sqlite(source, target, snapshot=False):
    """Copy any book the engine can read into a new SQLite book. The source is untouched.

    A target ending in .xml is written as XML. `snapshot` says the source is a private copy
    of a book in use, so the lock copied along with it means nothing.

    Returns the postponed dates of scheduled transactions, {"name", "date"} each. SQLite
    books cannot hold them, so these are lost.
    """
    from . import planning
    with build(target) as unfinished, tempfile.TemporaryDirectory() as folder:
        copy = shutil.copy(source, os.path.join(folder, "book"))
        old = Book(copy, SessionOpenMode.SESSION_BREAK_LOCK if snapshot
                   else SessionOpenMode.SESSION_NORMAL_OPEN)
        new = Book(unfinished, SessionOpenMode.SESSION_NEW_STORE)
        native.fix_budget_signs(old.qof)
        lost = planning.postponed(old)
        old.session.swap_data(new.session)
        new._write_all()
        new.close()
        old.session.end()  # now holds the empty book, so do not save it
        old.session.destroy()
        old.session = None
        old._guard.release(clean=True)
    return lost
