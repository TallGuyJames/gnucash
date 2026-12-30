"""The whole book as a GnuCash XML file, out and in."""

import asyncio
import gzip
import logging
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ..auth import Admin
from ..child import convert_book
from ..deps import Db, Read
from ..errors import ApiError

router = APIRouter(prefix="/book")

log = logging.getLogger("gncweb.book_file")

REPLACED = "Your book was replaced, but the server could not record that. Reload the page to see it."
NOT_EMPTY = "This book already has accounts or transactions. A GnuCash file can only be imported into an empty book."


def _prefix(settings) -> str:
    return f".import-{settings.book.name}-"


def sweep(settings) -> None:
    """Remove the working folders of a server that was killed. They hold whole books."""
    for folder in (*settings.data.glob("export-*"), *settings.book.absolute().parent.glob(f"{_prefix(settings)}*")):
        shutil.rmtree(folder, ignore_errors=True)


def _snapshot(book: Path, target: Path) -> None:
    with closing(sqlite3.connect(f"{book.absolute().as_uri()}?mode=ro", uri=True, timeout=30)) as source:
        with closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
            # Left in write-ahead mode by the worker. A copy should be a single plain file.
            copy.execute("PRAGMA journal_mode = DELETE")


def _pack(source: Path, target: Path) -> None:
    """GnuCash opens compressed books as they are. It writes some already compressed."""
    with open(source, "rb") as file:
        packed = file.read(2) == b"\x1f\x8b"
    if packed:
        os.replace(source, target)
        return
    with open(source, "rb") as file, gzip.open(target, "wb") as out:
        shutil.copyfileobj(file, out)


@router.get("/export")
async def export(user: Admin, db: Db, request: Request):
    settings = request.app.state.settings
    folder = Path(tempfile.mkdtemp(prefix="export-", dir=settings.data))
    try:
        await asyncio.to_thread(_snapshot, settings.book, folder / "snapshot.gnucash")
        try:
            counts = await convert_book("export", folder / "snapshot.gnucash", folder / "book.xml")
        except ApiError:
            raise ApiError("engine", "The book could not be exported.") from None
        await asyncio.to_thread(_pack, folder / "book.xml", folder / "book.gnucash")
        row = db.begin_write(user.email, "book.export", None, None, None, "")
        db.finish_write(row, user.email, None, counts, None, None)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    name = f"book-{datetime.now(UTC):%Y-%m-%d}.gnucash"
    return FileResponse(
        folder / "book.gnucash",
        media_type="application/octet-stream",
        filename=name,
        background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True),
    )


def _lost_dates(lost: list[dict]) -> str:
    shown = [f"{item['name'][:80]} on {date.fromisoformat(item['date']):%B %-d, %Y}" if item["date"] else item["name"][:80] for item in lost[:20]]
    more = f", and {len(lost) - 20} more" if len(lost) > 20 else ""
    return (
        f"Some scheduled dates were postponed in the desktop program, and they will be lost here: {'; '.join(shown)}{more}. "
        "Nothing is imported yet. Post them in the desktop program and save the file again, or write them down and enter them here afterwards."
    )


def _write(path: Path, data: bytes) -> None:
    with open(path, "wb") as file:
        file.write(data)
        os.fsync(file.fileno())


@router.post("/import", status_code=201)
async def import_book(user: Admin, read: Read, db: Db, request: Request, confirm_lost_dates: bool = False):
    """The body is a GnuCash XML book, compressed or not. It becomes this book. The empty
    book it replaces and the uploaded file are both kept in the data folder.

    Postponed dates of scheduled transactions cannot be kept. If the file has any, this answers
    `conflict` on `confirm_lost_dates` and names them. Send it again with that set to go on."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise ApiError("invalid", "Send the file as application/octet-stream.", "file")
    settings, worker = request.app.state.settings, request.app.state.worker
    if any((await read("book.counts")).values()):  # Checked again once the book is closed to others.
        raise ApiError("conflict", NOT_EMPTY)
    data = await request.body()
    if not data:
        raise ApiError("invalid", "The file is empty.", "file")
    folder = Path(tempfile.mkdtemp(prefix=_prefix(settings), dir=settings.book.absolute().parent))
    try:
        await asyncio.to_thread(_write, folder / "upload", data)
        counts = await convert_book("import", folder / "upload", folder / "new.gnucash", settings.import_memory)
        if counts["lost_dates"] and not confirm_lost_dates:
            raise ApiError("conflict", _lost_dates(counts["lost_dates"]), "confirm_lost_dates")
        kept = settings.data / "replaced" / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        row = db.begin_write(user.email, "book.import", None, None, None, "", {"kept_as": kept.name})
        try:
            await worker.replace_book(folder / "new.gnucash", kept, folder / "upload", user.email, NOT_EMPTY)
        except ApiError as error:
            # Every one of these leaves the old book in place, even when the engine was lost.
            try:
                db.abandon_write(row, user.email, None, keep_key=False)
            except sqlite3.Error:
                log.exception("Audit row %s stays unknown, but the book was not replaced", row)
            if error.unknown:
                raise ApiError("unavailable", "The accounting engine stopped, so your book has not been replaced. Try again.") from None
            raise
        result = {**counts, "kept_as": kept.name}
        try:
            db.finish_write(row, user.email, "book", result, None, None)
        except Exception:
            log.exception("Audit row %s stays unknown, but the book was replaced", row)
            raise ApiError("unavailable", REPLACED, unknown=True) from None
        return result
    finally:
        shutil.rmtree(folder, ignore_errors=True)
