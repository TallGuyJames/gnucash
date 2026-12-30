"""Starts the engine worker, talks to it one request at a time, and restarts it if it dies.

A request is sent once. If the worker dies or takes too long, the caller gets `unavailable`
with `unknown=True`, because the engine may have saved the change before it stopped.
"""

import asyncio
import logging
import multiprocessing
import os
import shutil
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .errors import ApiError
from .launch import run

log = logging.getLogger("gncweb.worker")

DOWN = "The accounting engine is not running. Try again shortly."
BUSY = "The accounting engine is busy. Try again shortly."
TOO_MANY = "You already have many requests waiting. Try again shortly."
LOST = "The accounting engine stopped before it answered. Check whether your change was saved."


def _exchange(conn, message: dict | None, timeout: float):
    if message:
        conn.send(message)
    if not conn.poll(timeout):
        raise TimeoutError("no answer in time")
    return conn.recv()


def _keep(book: Path, kept: Path, upload: Path) -> None:
    if any(path.exists() and path.stat().st_size for path in (Path(f"{book}-wal"), Path(f"{book}-journal"))):
        raise ApiError("unavailable", "The book did not close cleanly. Try again.")
    kept.mkdir(mode=0o700, parents=True)
    for source, name in ((book, "book.gnucash"), (upload, "uploaded.gnucash")):
        shutil.copy2(source, kept / name)
        with open(kept / name, "rb") as file:
            os.fsync(file.fileno())


class Supervisor:
    QUEUE = 64
    PER_USER = 16  # So that one person, or one bad script, cannot fill the queue for everybody.
    SHUTDOWN = 20.0

    def __init__(self, target: str, book: str, timeout: float = 30.0, start_timeout: float = 120.0):
        self.target, self.book = target, book
        self.timeout, self.start_timeout = timeout, start_timeout
        self.lock = asyncio.Lock()
        self.pool = ThreadPoolExecutor(1, "worker-pipe")
        self.process = self.conn = None
        self.next_id = self.failures = self.waiting = 0
        self.asked: Counter[str] = Counter()  # Requests in the queue, by user.
        self.writes: frozenset[str] = frozenset()  # Every operation that may change the book.
        self.retry_at = 0.0
        self.closing = False
        self.tasks: set[asyncio.Task] = set()
        self.recovery: asyncio.Task | None = None

    async def start(self) -> None:
        """Try once now. If the book cannot be opened yet, keep trying in the background."""
        try:
            async with self.lock:
                await self._ensure()
        except ApiError:
            self._recover_soon()

    async def call(self, op: str, args: dict, user: str, timeout: float | None = None, *, write: bool = False):
        """Only Writer passes `write`. Otherwise an operation that changes the book is refused,
        because the change would be missing from the audit log."""
        if self.closing:
            raise ApiError("unavailable", DOWN)
        if self.waiting >= self.QUEUE:
            raise ApiError("unavailable", BUSY)
        if self.asked[user] >= self.PER_USER:
            raise ApiError("unavailable", TOO_MANY)
        self.waiting += 1
        self.asked[user] += 1
        # Shielded: a browser that hangs up must not free the pipe while a reply is due.
        task = asyncio.create_task(self._call(op, args, user, timeout or self.timeout, write))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return await asyncio.shield(task)

    async def _call(self, op, args, user, timeout, write):
        try:
            try:
                await asyncio.wait_for(self.lock.acquire(), self.timeout)
            except TimeoutError:
                raise ApiError("unavailable", BUSY) from None
            try:
                if self.closing:
                    raise ApiError("unavailable", DOWN)
                await self._ensure()
                if write != (op in self.writes):
                    log.error("%s was sent as a %s, but it is not one", op, "write" if write else "read")
                    raise ApiError("internal", "Something went wrong on the server.")
                return await self._request(op, args, user, timeout)
            finally:
                self.lock.release()
        finally:
            self.waiting -= 1
            self.asked[user] -= 1
            if not self.asked[user]:
                del self.asked[user]

    async def _request(self, op, args, user, timeout):
        self.next_id += 1
        message = {"id": self.next_id, "op": op, "args": args, "user": user}
        try:
            reply = await self._send(message, timeout)
            if reply["id"] != message["id"]:
                raise ValueError("answer to a different request")
            self.failures = 0
            if reply["ok"]:
                return reply["result"]
            error = reply["error"]
            failed = error["code"] == "engine"
            error = ApiError(error["code"], error["message"], error.get("field"), unknown=failed)
            if failed:
                # After a failed write the worker exits, since its memory may be wrong. Give it
                # a moment, so that the next request does not go to a dying process.
                await asyncio.to_thread(self.process.join, 0.5)
        except Exception as exc:
            log.error("Lost the worker during %s: %s %s", op, type(exc).__name__, exc)
            self._reap()
            self._recover_soon()
            raise ApiError("unavailable", LOST, unknown=True) from None
        raise error

    async def _send(self, message, timeout):
        future = asyncio.get_running_loop().run_in_executor(self.pool, _exchange, self.conn, message, timeout)
        future.add_done_callback(lambda done: done.cancelled() or done.exception())  # Seen, even if we are cancelled.
        done, _ = await asyncio.wait({future}, timeout=timeout + 2)
        if not done:  # Stuck sending. Killing the worker breaks the pipe and frees the thread.
            self.process.kill()
        return await future

    async def _ensure(self) -> None:
        if self.process and self.process.is_alive():
            return
        self._reap()
        if time.monotonic() < self.retry_at:
            raise ApiError("unavailable", DOWN)
        self.failures += 1  # Until it answers a request. Opening the book is not enough.
        context = multiprocessing.get_context("spawn")
        self.conn, child = context.Pipe()
        self.process = context.Process(target=run, args=(self.target, child, self.book), daemon=True)
        try:
            self.process.start()
            child.close()  # Otherwise the pipe stays open when the worker dies.
            reply = await self._send(None, self.start_timeout)
            if not reply["ready"]:
                raise RuntimeError(reply["error"]["message"])
            self.writes = frozenset(reply["writes"])
        except BaseException as exc:
            child.close()
            self._reap()
            self._back_off()
            if not isinstance(exc, Exception):
                raise
            log.error("The worker could not open the book: %s %s", type(exc).__name__, exc)
            raise ApiError("unavailable", DOWN) from None
        if self.failures > 3:
            self._back_off()  # Used only if this one dies too.
        asyncio.get_running_loop().add_reader(self.process.sentinel, self._died, self.process)
        log.info("Worker %s is ready", self.process.pid)

    def _back_off(self) -> None:
        self.retry_at = time.monotonic() + min(60, 2**self.failures / 2)

    def _died(self, process) -> None:
        asyncio.get_running_loop().remove_reader(process.sentinel)
        process.join()  # The sentinel fires a moment before is_alive() turns false.
        if process is self.process and not self.closing:
            log.error("Worker %s stopped", process.pid)
            self._recover_soon()

    def _recover_soon(self) -> None:
        if not self.closing and (self.recovery is None or self.recovery.done()):
            self.recovery = asyncio.create_task(self._recover())

    async def _recover(self) -> None:
        while not self.closing:
            try:
                async with self.lock:
                    await self._ensure()
                return
            except ApiError:
                await asyncio.sleep(max(0.05, self.retry_at - time.monotonic()))

    def _reap(self) -> None:
        """Make sure the old process is gone. Two writers must never overlap."""
        process, self.process = self.process, None
        conn, self.conn = self.conn, None
        if process and process.pid:
            asyncio.get_running_loop().remove_reader(process.sentinel)
            if process.is_alive():
                process.kill()
            process.join()
        if conn:
            conn.close()

    async def replace_book(self, new: Path, kept: Path, upload: Path, user: str, not_empty: str) -> None:
        """Put `new` in place of an empty book, with nobody able to write in between.

        The old book and the uploaded file are copied to the folder `kept` first. If the new
        book will not open, the old one comes back.
        """
        if self.closing:
            raise ApiError("unavailable", DOWN)
        async with self.lock:
            await self._ensure()
            if any((await self._request("book.counts", {}, user, self.timeout)).values()):
                raise ApiError("conflict", not_empty)
            await self._stop()
            book, old = Path(self.book), new.with_name("old.gnucash")
            try:
                try:
                    await asyncio.to_thread(_keep, book, kept, upload)
                    os.link(book, old)
                    os.replace(new, book)
                except OSError as exc:
                    log.error("Could not replace the book: %s", exc)
                    shutil.rmtree(kept, ignore_errors=True)  # An incomplete copy.
                    raise ApiError(
                        "unavailable", "The new book could not be put in place, so your book has not been changed. "
                        "The disk may be full."
                    ) from None
                try:
                    await self._ensure()
                except ApiError:
                    # What the new book left in its log must never be played into the old one.
                    for ending in ("-wal", "-shm", "-journal"):
                        Path(f"{book}{ending}").unlink(missing_ok=True)
                    os.replace(old, book)  # Needs no space, unlike a copy.
                    self.retry_at = 0.0
                    raise ApiError("invalid", "The imported book could not be opened.", "file") from None
            finally:
                self._recover_soon()

    async def _stop(self) -> None:
        """Let the worker close the book itself."""
        if self.process and self.process.is_alive():
            asyncio.get_running_loop().remove_reader(self.process.sentinel)  # This is no accident.
            try:
                self.conn.send(None)
            except OSError:
                pass  # It has just died.
            await asyncio.to_thread(self.process.join, self.SHUTDOWN)
            if self.process.exitcode != 0:
                log.error("The worker did not close cleanly (%s)", self.process.exitcode)
        self._reap()

    async def close(self) -> None:
        """Finish the request in hand, then let the worker close the book itself."""
        self.closing = True
        if self.recovery:
            self.recovery.cancel()
            await asyncio.wait({self.recovery})
        async with self.lock:
            await self._stop()
        self.pool.shutdown()
