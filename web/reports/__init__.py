"""Run GnuCash's own reports without a GUI.

    html = await run_report(snapshot_path, "balance_sheet", {"date": "2025-06-30"})
    forms = catalogue()

`book_path` must be a finished snapshot (one SQLite file made with the online backup API),
not the live book. Each run copies it to a private temporary folder, works on that copy in a
short-lived process, and deletes the folder. The snapshot itself is only ever read.

`GNCWEB_GNUCASH` names the GnuCash install prefix, or a build directory. Default /opt/gnucash.
"""

import asyncio
import json
import os
import re
import shutil
import signal
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from web.engine.rows import DAMAGED, count_rows

from .catalogue import ReportError, build_request, catalogue
from .sanitize import CHANGED, clean, encode, encode_name

__all__ = ["ReportError", "catalogue", "run_report"]

SCRIPT = Path(__file__).with_name("run.scm")
TIMEOUT = 60  # seconds
MEMORY = 1536 * 1024 * 1024  # bytes of address space
# Table cells in one page. About 5,000 transactions in the general ledger; a slow phone needs
# some 10 seconds to lay that out, and stops responding at a few times as many.
MAX_CELLS = 60_000
# Columns that hold keys or engine words, and account names, which are handled on their own.
_KEEP = {("slots", "name"), ("accounts", "name")}


def _state(book_path):
    """The file's identity, size and time. Refuses a book that still has changes beside it."""
    for suffix in ("-wal", "-journal"):
        beside = Path(f"{book_path}{suffix}")
        if beside.exists() and beside.stat().st_size:
            raise ReportError("engine", "The book could not be read.") from ValueError(
                f"not a finished snapshot: it has a {suffix} file"
            )
    found = os.stat(book_path)
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns


def _fiscal_year_start(book_path):
    """MM-DD, from the last day of the year that GnuCash keeps in the book."""
    # "immutable" stops SQLite from making files next to the snapshot.
    uri = Path(book_path).absolute().as_uri() + "?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute(
                "SELECT gdate_val FROM slots WHERE name = 'fy_end' AND obj_guid = (SELECT guid FROM books)"
            ).fetchone()
    except sqlite3.Error:
        row = None  # _prepare reports a book that cannot be read
    if not row or not row[0]:
        return "01-01"
    digits = str(row[0]).replace("-", "")
    month, day = int(digits[4:6]), int(digits[6:8])
    last = date(2001, month, min(day, 28) if month == 2 else day)
    return f"{last + timedelta(1):%m-%d}"


def _prepare(book_path, folder, request):
    """Copy the book, make its text safe for HTML, and write the request."""
    copy = folder / "book.gnucash"
    try:
        # Changes waiting beside the book would be missing from the copy, with no sign of it.
        # SQLite puts them next to the real file, so follow links first. Look again afterwards,
        # in case someone wrote during the copy.
        book_path = Path(book_path).resolve()
        before = _state(book_path)
        shutil.copyfile(book_path, copy)
        if _state(book_path) != before:
            raise ReportError("engine", "The book could not be read.") from ValueError(
                "not a finished snapshot: it changed while it was copied"
            )
        with closing(sqlite3.connect(copy)) as db:
            db.create_function("html_safe", 1, encode, deterministic=True)
            db.create_function("one_name", 1, encode_name, deterministic=True)
            # Losing this copy costs nothing, so skip the disk syncs.
            db.execute("PRAGMA synchronous = OFF")
            # Quotes are kept as invoices that are never posted. No report may show one as an invoice.
            quotes = "(SELECT obj_guid FROM slots WHERE name = 'gncweb-quote')"
            db.execute(f"DELETE FROM entries WHERE invoice IN {quotes}")
            db.execute(f"DELETE FROM invoices WHERE guid IN {quotes}")
            # An account "A:B" and an account B inside A have the same full name, and lists
            # grouped by that name would add them together. `clean` turns this back into ":".
            db.execute("UPDATE accounts SET name = one_name(name) WHERE name IS NOT NULL")
            tables = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            for table in tables:
                for _, column, kind, *_ in db.execute(f'PRAGMA table_info("{table}")').fetchall():
                    if kind.lower().startswith(("text", "varchar")) and (table, column) not in _KEEP:
                        db.execute(
                            f'UPDATE "{table}" SET "{column}" = html_safe("{column}") '
                            f'WHERE "{column}" GLOB ?', (f"*[{CHANGED}]*",)
                        )
            currency = db.execute(
                "SELECT c.mnemonic FROM accounts a JOIN commodities c ON c.guid = a.commodity_guid "
                "WHERE c.namespace = 'CURRENCY' GROUP BY c.guid ORDER BY count(*) DESC, c.mnemonic LIMIT 1"
            ).fetchone()
            db.commit()
            rows = count_rows(db)
    except (OSError, sqlite3.Error) as error:
        damaged = type(error) is sqlite3.DatabaseError  # not one of its kinds, such as "locked"
        raise ReportError("engine", DAMAGED if damaged else "The book could not be read.") from error
    options = [
        [section, name, kind, currency[0] if currency else "USD", field] if kind == "book_currency"
        else [section, name, kind, value, field]
        for section, name, kind, value, field in request["options"]
    ]
    (folder / "request.json").write_text(
        json.dumps({"book": str(copy), "rows": rows, "damaged": DAMAGED,
                    "template": request["template"], "options": options}),
        encoding="utf-8",
    )


def _environment(folder):
    prefix = Path(os.environ.get("GNCWEB_GNUCASH", "/opt/gnucash"))
    libraries = [prefix / "lib", prefix / "lib" / "gnucash"]
    # Compiled Scheme sits under the multiarch folder that Guile itself uses.
    compiled = [str(path) for path in sorted(prefix.glob("lib/**/guile/*/site-ccache"))]
    source = [str(path) for path in sorted(prefix.glob("share/guile/site/*")) if path.name[0].isdigit()]
    if not compiled or not source:
        raise ReportError("unavailable", "The report engine is not installed.")
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        # An empty home, so no saved reports or settings (which are Scheme code) are loaded.
        "HOME": str(folder),
        "GNC_USERDATA_DIR": str(folder),
        "TMPDIR": str(folder),
        "LD_LIBRARY_PATH": ":".join(map(str, libraries)),
        "GUILE_LOAD_PATH": ":".join(source),
        "GUILE_LOAD_COMPILED_PATH": ":".join(compiled),
        "GUILE_AUTO_COMPILE": "0",
    }
    if "TZ" in os.environ:
        env["TZ"] = os.environ["TZ"]
    if (prefix / "CMakeCache.txt").exists():
        env |= {"GNC_UNINSTALLED": "YES", "GNC_BUILDDIR": str(prefix)}
    return env


async def _execute(folder, timeout, memory):
    # RLIMIT_CPU is a second stop, in case this process dies before it can enforce the timeout.
    process = await asyncio.create_subprocess_exec(
        "prlimit", f"--as={memory}", f"--cpu={int(timeout) + 5}", "--core=0",
        "guile", "--no-auto-compile", "-s", str(SCRIPT), str(folder),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env=_environment(folder),
        cwd=folder,
        start_new_session=True,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        raise ReportError(
            "unavailable", "The report took too long. Try a shorter period or fewer accounts."
        ) from None
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    return process.returncode, stderr.decode("utf-8", "replace")


async def run_report(book_path, report, options=None, *, timeout=TIMEOUT, memory=MEMORY):
    """Return the report as one self-contained HTML page. Raises ReportError."""
    build_request(report, options or {})  # refuse a bad request before opening the book
    year_start = await asyncio.to_thread(_fiscal_year_start, book_path)
    request = build_request(report, options or {}, fiscal_year_start=year_start)
    html, note = await _run(book_path, request, timeout, memory)
    # Refuse the whole page. A shortened list would look complete and be wrong.
    if len(re.findall("<t[dh][ >]", html)) > MAX_CELLS:
        lines = len(re.findall("<tr[ >]", html))
        raise ReportError(
            "invalid",
            f"This report is too long to show ({lines:,} lines). Try a shorter period or fewer accounts.",
        )
    return await asyncio.to_thread(clean, html, request["title"], note)


async def _run(book_path, request, timeout, memory):
    with tempfile.TemporaryDirectory(prefix="gncweb-report-") as name:
        folder = Path(name)
        preparing = asyncio.ensure_future(asyncio.to_thread(_prepare, book_path, folder, request))
        try:
            await asyncio.shield(preparing)
        except asyncio.CancelledError:
            # The thread cannot be stopped. Let it finish, or it may write while the folder is
            # being deleted and leave a copy of the book behind.
            await asyncio.wait([preparing])
            raise
        status, stderr = await _execute(folder, timeout, memory)
        problem = folder / "error.json"
        if problem.exists():
            details = json.loads(problem.read_text("utf-8"))
            error = ReportError(details["code"], details["message"], details["field"])
            error.details = stderr[-4000:]
            raise error
        result = folder / "out.html"
        if status or not result.exists():
            message = "The report could not be produced."
            if re.search("out of memory|cannot allocate memory", stderr, re.I):
                message = "The report is too large. Try a shorter period or fewer accounts."
            error = ReportError("engine", message)
            error.details = stderr[-4000:]
            raise error
        return result.read_text("utf-8"), _unpriced_note(folder / "unpriced.json")


def _unpriced_note(path):
    currency, *others = json.loads(path.read_text("utf-8")) if path.exists() else [None]
    if not others:
        return ""
    return (
        f"Amounts in {', '.join(others)} could not be converted to {currency}, because an exchange "
        f"rate or price is missing. They are listed separately and are not in the {currency} totals."
    )
