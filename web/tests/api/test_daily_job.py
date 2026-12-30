"""The daily job with the real engine: one scheduled transaction that fails costs only itself."""

import asyncio
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from web.api import control, maintenance
from web.api.auth import User
from web.api.control import ask
from web.api.errors import ApiError

from .test_engine_e2e import accounts, call  # noqa: F401  (fixtures)
from .test_engine_e2e import real as engine  # noqa: F401


@pytest.fixture
def real(engine):  # noqa: F811
    return replace(engine, worker="web.tests.api.dying_worker:main")


def job(real):
    return ask(real.data, "maintain", 120)["steps"]["scheduled_transactions"]


def entered(call):  # noqa: F811
    return Counter(item["description"] for item in call("GET", "/search?limit=100")["items"])


@pytest.fixture
def three(call, accounts):  # noqa: F811
    """Due today. The engine lists them by name, so the bad one is in the middle."""
    bank, food = accounts
    writer, pat = call.app.state.writer, User("pat@example.com", "admin")
    return {
        name: call.client.portal.call(writer, pat, "scheduled.create", {
            "name": name, "frequency": "monthly", "start_date": date.today().isoformat(), "auto_create": True,
            "splits": [{"account_id": food, "value": "12.50"}, {"account_id": bank, "value": "-12.50"}],
        })["id"]
        for name in ("Alpha", "Breaks", "Cable")
    }


@pytest.mark.parametrize("how, saved", [("before", 0), ("after", 1), ("fault", 0)])
def test_the_middle_one_fails(call, real, three, monkeypatch, capsys, how, saved):  # noqa: F811
    mode, tries = Path(f"{real.book}.mode"), Path(f"{real.book}.tries")
    mode.write_text(how)
    first = job(real)
    assert not first["ok"] and first["posted"] == 2
    assert [(p["scheduled_id"], p["name"]) for p in first["problems"]] == [(three["Breaks"], "Breaks")]
    assert "private detail" not in str(first)
    good = Counter(Alpha=1, Cable=1)
    assert entered(call) == good + Counter(Breaks=saved)
    assert tries.read_text().split() == [how]  # Not tried again in the same run.

    rows = call("GET", "/audit?email=maintenance")["items"]
    assert {row["object_id"]: row["outcome"] for row in rows} == {
        three["Alpha"]: "ok", three["Breaks"]: "unknown", three["Cable"]: "ok"}

    # The next day, still broken. What was saved is not due any more, so nothing is tried.
    monkeypatch.setenv("GNCWEB_DATA", str(real.data))
    monkeypatch.setattr("sys.argv", ["control", "maintain"])
    assert control.main() == (0 if saved else 1)  # The exit code is what raises the alert.
    assert '"posted": 0' in capsys.readouterr().out
    assert entered(call) == good + Counter(Breaks=saved)
    assert len(tries.read_text().split()) == (1 if saved else 2)

    mode.unlink()  # Repaired.
    assert job(real) == {"ok": True, "posted": 1 - saved, "problems": []}
    assert job(real) == {"ok": True, "posted": 0, "problems": []}
    assert entered(call) == good + Counter(Breaks=1)


def test_one_that_cannot_be_posted_is_listed_without_a_write(call, real, three):  # noqa: F811
    food = next(a for a in call("GET", "/accounts")["items"] if a["name"] == "Food")
    call("PATCH", f"/accounts/{food['id']}", {"version": food["version"], "placeholder": True})
    result = job(real)
    assert (result["ok"], result["posted"], len(result["problems"])) == (False, 0, 3)
    assert call("GET", "/audit?email=maintenance")["items"] == []


def run(monkeypatch, call, writer):  # noqa: F811
    monkeypatch.setattr(maintenance, "ENTER_FOR", 0.3)
    state = SimpleNamespace(worker=SimpleNamespace(call=call), writer=writer)
    return asyncio.run(maintenance.scheduled_transactions(state))


def test_an_engine_that_stays_away_ends_the_run(monkeypatch):
    """The rest is listed as not tried, and the job does not wait for ever."""
    sent = []

    async def call(op, args, user):  # noqa: F811
        if op == "scheduled.due":
            return {"items": [{"scheduled_id": name, "name": name, "due": True, "auto_create": True, "problem": None}
                              for name in "abc"]}
        if sent:
            raise ApiError("unavailable", "Not running.")

    async def writer(user, op, args, timeout):
        sent.append(args["id"])
        raise ApiError("unavailable", "Lost.", unknown=True)

    result = run(monkeypatch, call, writer)
    assert sent == ["a"] and not result["ok"]
    assert [p["problem"].split(",")[0] for p in result["problems"]] == ["Lost.", "Not tried", "Not tried"]
