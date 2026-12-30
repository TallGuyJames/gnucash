"""The one path every change to the book takes: idempotency, engine, audit."""

import asyncio
import hashlib
import logging
import sqlite3

from .auth import User
from .db import Database, dump
from .errors import ApiError
from .supervisor import Supervisor

log = logging.getLogger("gncweb.writes")

UNRECORDED = "Your change was probably saved, but the server could not record that. Check before you enter it again."


class Writer:
    def __init__(self, db: Database, worker: Supervisor):
        self.db, self.worker = db, worker
        self.running: dict[tuple[str, str], tuple[str, asyncio.Task]] = {}
        self.tasks: set[asyncio.Task] = set()

    async def __call__(
        self,
        user: User,
        op: str,
        args: dict,
        *,
        read: str | None = None,
        request_id: str | None = None,
        deletes: bool = False,
        timeout: float | None = None,
    ):
        """Run a write and record it.

        read        the operation that returns the object as it is now, called with args["id"]
                    if there is one. Give it for every change to something that exists; it
                    fills in `before`.
        request_id  for an operation that does not take one itself. Otherwise put it in args.
        deletes     the object is gone afterwards.

        With a request_id, a repeat gets the first result, even while the first is
        still running.
        """
        request_id = request_id or args.get("request_id")
        digest = hashlib.sha256(dump([op, args]).encode()).hexdigest()
        key = (user.email, request_id)
        if request_id:
            # No await between these checks and storing the task below.
            if key in self.running:
                first, task = self.running[key]
                self._same(first, digest)
                return await asyncio.shield(task)
            if known := self.db.find_key(user.email, request_id):
                self._same(known["digest"], digest)
                if known["result"] is not None:
                    return known["result"]
        # Shielded, so that a browser hanging up cannot lose the audit row.
        task = asyncio.create_task(self._perform(user, op, args, request_id, digest, read, deletes, timeout))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        if request_id:
            self.running[key] = (digest, task)
            task.add_done_callback(lambda _: self.running.pop(key))
        return await asyncio.shield(task)

    @staticmethod
    def _same(first: str, second: str) -> None:
        if first != second:
            raise ApiError("conflict", "This request id was already used for a different change.", "request_id")

    async def _perform(self, user, op, args, request_id, digest, read, deletes, timeout):
        before = None
        if read:
            before = await self.worker.call(read, {"id": args["id"]} if "id" in args else {}, user.email)
            # The engine checks this again. Here it proves that `before` is what gets changed.
            if "version" in args and before["version"] != args["version"]:
                raise ApiError("stale", "Someone else changed this after you opened it. Reload and try again.")
        retry = bool(request_id and self.db.find_key(user.email, request_id))
        audit_id = self.db.begin_write(user.email, op, args.get("id"), before, request_id, digest, args)
        try:
            result = await self.worker.call(op, args, user.email, timeout, write=True)
        except ApiError as exc:
            # An engine failure is not a refusal: part of the change may have been saved.
            if not exc.unknown:
                try:
                    self.db.abandon_write(audit_id, user.email, request_id, keep_key=retry)
                except sqlite3.Error:
                    log.exception("Audit row %s stays unknown, but the engine refused the change", audit_id)
            raise
        try:
            object_id = args.get("id") or result.get("id") or "book"  # "book": a change to the book as a whole.
            self.db.finish_write(audit_id, user.email, object_id, None if deletes else result, request_id, result)
        except Exception:
            # The book has changed. A plain failure here would invite the user to enter it twice.
            log.exception("Audit row %s stays unknown, but the change was saved", audit_id)
            raise ApiError("unavailable", UNRECORDED, unknown=True) from None
        return result

    async def drain(self) -> None:
        if self.tasks:
            await asyncio.wait(self.tasks)
