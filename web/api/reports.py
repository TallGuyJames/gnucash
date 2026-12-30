"""Runs reports on a snapshot of the book, and holds each page until the browser has shown it."""

import asyncio
import logging
import secrets
import sqlite3
import tempfile
import time
from collections import OrderedDict
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from web.reports import ReportError, run_report

from .errors import ApiError
from .pdf import to_pdf

log = logging.getLogger("gncweb.reports")


def snapshot(book: Path, target: Path) -> None:
    """The online backup sees changes still in the write-ahead log. It never blocks the worker."""
    with (
        closing(sqlite3.connect(f"file:{quote(str(book))}?mode=ro", uri=True, timeout=10)) as source,
        closing(sqlite3.connect(target)) as copy,
    ):
        source.backup(copy)


class Reports:
    RUNNING = 1  # A run may need over 1 GB of memory.
    WAITING = 4
    KEEP_SECONDS = 15 * 60
    KEEP_BYTES = 64 * 1024 * 1024

    def __init__(self, book: Path):
        self.book = book
        self.slots = asyncio.Semaphore(self.RUNNING)
        self.asked = 0
        self.pages: OrderedDict[str, tuple[str, float, bytes]] = OrderedDict()

    async def run(self, email: str, report: str, options: dict) -> str:
        """Run a report. Returns the id under which `page` finds it."""
        return self._keep(email, (await self.html(report, options)).encode())

    async def html(self, report: str, options: dict) -> str:
        return await self._in_turn(lambda: self._run(report, options))

    async def pdf(self, html: str, logo: bytes = b"") -> bytes:
        """Making a PDF needs much memory too, so it waits for its turn like a report."""
        return await self._in_turn(lambda: to_pdf(html, logo))

    async def _in_turn(self, work):
        if self.asked >= self.RUNNING + self.WAITING:
            raise ApiError("unavailable", "Several reports are already waiting. Try again shortly.")
        self.asked += 1
        try:
            async with self.slots:
                return await work()
        finally:
            self.asked -= 1

    async def _run(self, report, options) -> str:
        with tempfile.TemporaryDirectory(prefix="gncweb-snapshot-") as folder:
            copy = Path(folder) / "book.gnucash"
            try:
                copying = asyncio.create_task(asyncio.to_thread(snapshot, self.book, copy))
                try:
                    await asyncio.shield(copying)
                finally:  # If cancelled, let the thread finish before its folder is deleted.
                    await asyncio.wait({copying})
                return await run_report(copy, report, options)
            except ReportError as exc:
                if exc.details:
                    log.error("Report %s failed: %s", report, exc.details)
                raise ApiError(exc.code, exc.message, exc.field) from None
            except sqlite3.Error as exc:
                log.error("Could not copy the book for a report: %s", exc)
                raise ApiError("unavailable", "The book could not be read. Try again shortly.") from None

    def _keep(self, email: str, page: bytes) -> str:
        self._forget_old()
        id = secrets.token_hex(16)
        self.pages[id] = (email, time.monotonic() + self.KEEP_SECONDS, page)
        while len(self.pages) > 1 and sum(len(kept) for *_, kept in self.pages.values()) > self.KEEP_BYTES:
            self.pages.popitem(last=False)
        return id

    def page(self, email: str, id: str) -> bytes:
        self._forget_old()
        owner, _, page = self.pages.get(id, (None, 0, b""))
        if owner != email:
            raise ApiError("not_found", "This report is no longer available. Run it again.")
        return page

    def _forget_old(self) -> None:
        for id in [id for id, (_, until, _) in self.pages.items() if until < time.monotonic()]:
            del self.pages[id]
