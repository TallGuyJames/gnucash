"""What the server does once a day, started by gncweb-maintenance.timer.

To add a job, write a step below and list it in STEPS. A step must be safe to repeat, because
the timer catches up after downtime and people can start it by hand. Changes to the book go
through `write`, like everybody's, so they are in the audit log under the name "maintenance".
"""

import logging
from pathlib import Path

from .auth import User
from .errors import ApiError

log = logging.getLogger("gncweb.maintenance")
USER = User("maintenance", "admin")  # Not an email address, so nobody can sign in as this.
VERSION = Path(__file__).parents[2] / "VERSION"


async def scheduled_transactions(state) -> dict:
    """Enter the scheduled transactions that are due and set to be entered by themselves."""
    result = await state.writer(USER, "scheduled.run_automatic", {}, timeout=300)
    return {"ok": not result["problems"], "posted": result["posted"], "problems": result["problems"]}


async def old_request_ids(state) -> dict:
    return {"ok": True, "removed": state.db.forget_old_keys()}


STEPS = (scheduled_transactions, old_request_ids)


async def maintain(state) -> dict:
    """Run every step, even when an earlier one fails."""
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
    """Healthy means that the engine has the book open and answers."""
    version = VERSION.read_text().strip() if VERSION.exists() else "development"
    try:
        info = await state.worker.call("book.info", {}, USER.email)
    except ApiError as exc:
        return {"ok": False, "version": version, "error": exc.message}
    return {"ok": True, "version": version, "accounts": info["account_count"]}
