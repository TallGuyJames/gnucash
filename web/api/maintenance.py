"""What the server does once a day, started by gncweb-maintenance.timer.

To add a job, write a step below and list it in STEPS. A step must be safe to repeat, because
the timer catches up after downtime and people can start it by hand. Changes to the book go
through `write`, like everybody's, so they are in the audit log under the name "maintenance".
"""

import asyncio
import logging
import time
from pathlib import Path

from . import files
from .auth import User
from .errors import ApiError

log = logging.getLogger("gncweb.maintenance")
USER = User("maintenance", "admin")  # Not an email address, so nobody can sign in as this.
ENTER_ONE = 60  # Seconds for one scheduled transaction.
ENTER_FOR = 600  # Start no more after this. The command that asked waits 900.
VERSION = Path(__file__).parents[2] / "VERSION"


async def scheduled_transactions(state) -> dict:
    """Enter the scheduled transactions that are due and set to be entered by themselves.

    Each one is a write of its own, so a failure costs only that one, even when it stops the
    engine. Each is tried once in a run. After a failure nobody knows whether it was saved, so
    it is not sent again here. The next run asks the book what is still due.
    """
    end = time.monotonic() + ENTER_FOR
    due = await state.worker.call("scheduled.due", {}, USER.email)
    names = {item["scheduled_id"]: item for item in due["items"] if item["due"] and item["auto_create"]}
    posted, problems = 0, []
    for id, item in names.items():
        problem = item["problem"]
        if not problem and not await _engine_answers(state, end):
            problem = "Not tried, because the accounting engine did not answer in time."
        if not problem:
            try:
                result = await state.writer(USER, "scheduled.run_automatic", {"id": id}, timeout=ENTER_ONE)
                posted += result["posted"]
                problems += result["problems"]
                continue
            except ApiError as exc:
                problem = exc.message
            except Exception:
                log.exception("Scheduled transaction %s failed", id)
                problem = "It failed. See the server's log."
        problems.append({"scheduled_id": id, "name": item["name"], "problem": problem})
    return {"ok": not problems, "posted": posted, "problems": problems}


async def _engine_answers(state, end: float) -> bool:
    """Wait for the engine, which may be restarting after a failure."""
    while time.monotonic() < end:
        try:
            await state.worker.call("book.info", {}, USER.email)
            return True
        except ApiError:
            await asyncio.sleep(1)
    return False


async def old_request_ids(state) -> dict:
    return {"ok": True, "removed": state.db.forget_old_keys()}


async def unused_files(state) -> dict:
    # No await in between, so nothing can be attached between the list and the removal.
    return {"ok": True, "removed": files.remove_unused(state.settings.data, state.db.attached_files())}


STEPS = (scheduled_transactions, old_request_ids, unused_files)


async def maintain(state) -> dict:
    """Run every step, even when an earlier one fails."""
    if state.settings.trial.exists():
        return {"ok": False, "error": "A new release is being tried. Run this again when that is done."}
    steps = {}
    for step in STEPS:
        try:
            steps[step.__name__] = await step(state)
        except ApiError as exc:
            steps[step.__name__] = {"ok": False, "error": exc.message}
        except Exception:
            log.exception("%s failed", step.__name__)
            steps[step.__name__] = {"ok": False, "error": "It failed. See the server's log."}
    return {"ok": all(step["ok"] for step in steps.values()), "steps": steps}


async def check(state) -> dict:
    """Healthy means that the engine has the book open and answers, and that the UI is there.
    Fetching the UI would need a sign-in."""
    version = VERSION.read_text().strip() if VERSION.exists() else "development"
    try:
        info = await state.worker.call("book.info", {}, USER.email)
    except ApiError as exc:
        return {"ok": False, "version": version, "error": exc.message}
    if not (state.settings.ui / "index.html").is_file():
        return {"ok": False, "version": version, "error": "The UI is missing."}
    return {"ok": True, "version": version, "accounts": info["account_count"]}
