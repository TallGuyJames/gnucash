import asyncio
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from web.api import reports as api_reports
from web.api.reports import Reports, snapshot
from web.reports import ReportError

from .conftest import headers
from .test_engine_e2e import accounts, call, lunch, real  # noqa: F401  (fixtures)
from .test_worker import running

V1 = "/api/v1/reports"
# Without the report engine the test fails, unless it is left out on purpose.
needs_reports = pytest.mark.skipif(
    os.environ.get("GNCWEB_TESTS_WITHOUT_REPORTS") == "1", reason="GNCWEB_TESTS_WITHOUT_REPORTS is set"
)


@pytest.fixture
def plain_book(book):
    with sqlite3.connect(book.path) as con:
        con.execute("CREATE TABLE t (x)")
    con.close()


@pytest.fixture
def fake_run(monkeypatch, plain_book):
    """Replaces the report engine. Records what it was given and how many ran at once."""
    seen = {"paths": [], "now": 0, "most": 0}

    async def run_report(path, report, options):
        assert Path(path).exists()
        seen["paths"].append(Path(path))
        seen["now"] += 1
        seen["most"] = max(seen["most"], seen["now"])
        await asyncio.sleep(0.1)
        seen["now"] -= 1
        if report == "broken":
            raise ReportError("invalid", "Choose a budget.", "budget")
        return f"<p>{report} {options}</p>"

    monkeypatch.setattr(api_reports, "run_report", run_report)
    return seen


def test_catalogue(client):
    items = client.get(V1, headers=headers("viewer")).json()["items"]
    assert "balance_sheet" in {item["id"] for item in items}


def test_run_and_show(client, fake_run):
    response = client.post(f"{V1}/cash_flow/run", json={"options": {"a": 1}}, headers=headers("viewer"))
    assert response.status_code == 200
    page = client.get(response.json()["url"], headers=headers("viewer"))
    assert page.text == "<p>cash_flow {'a': 1}</p>"
    assert page.headers["Content-Type"] == "text/html; charset=utf-8"
    policy = page.headers["Content-Security-Policy"]
    assert "sandbox" in policy and "allow-scripts" not in policy and "frame-ancestors 'self'" in policy
    assert page.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert page.headers["Cache-Control"] == "no-store"
    # Somebody else's page, and one that never was.
    assert client.get(response.json()["url"], headers=headers("admin")).status_code == 404
    assert client.get(f"{V1}/pages/{'0' * 32}", headers=headers()).status_code == 404
    assert not any(path.parent.exists() for path in fake_run["paths"])


def test_refusals(client, fake_run):
    response = client.post(f"{V1}/broken/run", json={}, headers=headers())
    assert response.status_code == 422
    assert response.json()["error"] == {"code": "invalid", "message": "Choose a budget.", "field": "budget"}
    sent = headers(Origin="https://evil.example.com")
    assert client.post(f"{V1}/cash_flow/run", json={}, headers=sent).status_code == 403
    assert len(fake_run["paths"]) == 1
    assert not fake_run["paths"][0].parent.exists()


def test_missing_book(client, book):
    response = client.post(f"{V1}/cash_flow/run", json={}, headers=headers())
    assert response.status_code == 503
    assert not book.path.exists()


def test_one_at_a_time_and_a_short_queue(settings, cloudflare, fake_run):
    async def test():
        async with running(settings, cloudflare) as client:
            found = await asyncio.gather(*(client.post(f"{V1}/cash_flow/run", json={}) for _ in range(7)))
            assert sorted(response.status_code for response in found) == [200] * 5 + [503] * 2
            assert (await client.post(f"{V1}/cash_flow/run", json={})).status_code == 200

    asyncio.run(test())
    assert fake_run["most"] == 1


@pytest.mark.parametrize("stage", ["copying", "running"])
def test_hanging_up_deletes_the_snapshot(settings, cloudflare, fake_run, tmp_path, monkeypatch, stage):
    """The test client cancels the request outright, which is harsher than a real server."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    started = threading.Event()

    def slow(book, target):
        started.set()
        time.sleep(0.3)
        snapshot(book, target)

    monkeypatch.setattr(api_reports, "snapshot", slow)

    async def test():
        async with running(settings, cloudflare) as client:
            task = asyncio.create_task(client.post(f"{V1}/cash_flow/run", json={}))
            while not (started.is_set() if stage == "copying" else fake_run["now"]):
                await asyncio.sleep(0.01)
            assert list(tmp_path.glob("gncweb-*"))
            task.cancel()
            await asyncio.wait({task})
            assert list(tmp_path.glob("gncweb-*")) == []
            fake_run["now"] = 0
            assert (await client.post(f"{V1}/cash_flow/run", json={})).status_code == 200  # The slot is free.

    asyncio.run(test())


def test_pages_are_forgotten(tmp_path):
    store = Reports(tmp_path / "book")
    store.KEEP_BYTES = 10
    first = store._keep("a", b"123456")
    second = store._keep("a", b"123456")
    assert first not in store.pages and store.page("a", second) == b"123456"
    store.KEEP_SECONDS = -1
    third = store._keep("a", b"1")
    assert third in store.pages
    with pytest.raises(Exception, match="no longer available"):
        store.page("a", third)


def test_snapshot_includes_the_write_ahead_log(tmp_path):
    live = tmp_path / "a book?#%.gnucash"
    con = sqlite3.connect(live)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.execute("INSERT INTO t VALUES (2)")  # Not saved yet, so not in the snapshot.
    snapshot(live, tmp_path / "copy")
    con.close()
    assert not (tmp_path / "copy-wal").exists()  # Finished, as run_report requires.
    assert sqlite3.connect(tmp_path / "copy").execute("SELECT x FROM t").fetchall() == [(1,)]


def test_forms_start_at_the_fiscal_year(call):  # noqa: F811
    version = call("GET", "/settings")["version"]
    call("PATCH", "/settings", {"version": version, "fiscal_year_start": "04-06"})
    reports = {item["id"]: item for item in call("GET", "/reports")["items"]}
    start = next(o for o in reports["income_statement"]["options"] if o["id"] == "start")
    assert start["default"].endswith("-04-06")


@needs_reports
def test_real_report_of_a_live_book(call, accounts, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # Others may be running reports in /tmp.
    call("POST", "/transactions", lunch(accounts), expect=201)
    options = {"start": "2026-01-01", "end": "2026-01-31"}
    made = call("POST", "/reports/income_statement/run", {"options": options})
    html = call.app.state.reports.page("admin@example.com", made["id"]).decode()
    assert "Food" in html and "60.00" in html
    error = call("POST", "/reports/income_statement/run", {"options": {"start": "soon"}}, expect=422)["error"]
    assert error["field"] == "start"
    assert call("POST", "/reports/nothing/run", {}, expect=404)["error"]["code"] == "not_found"
    assert list(tmp_path.glob("gncweb-*")) == []


@needs_reports
def test_reports_follow_the_fiscal_year(call, accounts):  # noqa: F811
    """A period that starts by default on 1 January or 1 February, with lunch on 31 January."""
    call("POST", "/transactions", lunch(accounts), expect=201)

    def default():
        [report] = [item for item in call("GET", "/reports")["items"] if item["id"] == "income_statement"]
        return next(option["default"] for option in report["options"] if option["id"] == "start")

    def run():
        made = call("POST", "/reports/income_statement/run", {"options": {"end": "2026-12-31"}})
        return call.app.state.reports.page("admin@example.com", made["id"]).decode()

    assert default()[5:] == "01-01"
    assert "60.00" in run()
    version = call("GET", "/settings")["version"]
    call("PATCH", "/settings", {"version": version, "fiscal_year_start": "02-01"})
    assert default()[5:] == "02-01"
    assert "60.00" not in run()


@needs_reports
@pytest.mark.parametrize("index", ["sqlite_autoindex_transactions_1", "slots_guid_index"])
def test_no_report_of_a_damaged_book(call, accounts, real, index):  # noqa: F811
    """GnuCash would leave out the transactions that it cannot find, without a word."""
    call("POST", "/transactions", lunch(accounts), expect=201)
    options = {"options": {"date": "2026-01-31"}}
    call("POST", "/reports/balance_sheet/run", options)
    con = sqlite3.connect(real.book)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    [size] = con.execute("PRAGMA page_size").fetchone()
    [page] = con.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (index,)).fetchone()
    con.close()
    with open(real.book, "r+b") as file:
        file.seek((page - 1) * size)
        file.write(b"\xff" * 100)

    def refused():
        error = call.client.post(f"{V1}/balance_sheet/run", json=options, headers=headers("admin"))
        assert error.status_code == 500
        assert error.json()["error"]["message"] == "Part of this book could not be read. The file may be damaged."

    refused()  # The worker still has it open.
    call.client.portal.call(call.app.state.worker._stop)
    assert call.client.get("/api/v1/accounts", headers=headers("admin")).status_code >= 500  # A new one refuses it.
    assert call.app.state.worker.process is None
    refused()


@needs_reports
def test_portfolio_agrees_with_the_investments_screen(call, accounts):  # noqa: F811
    call("POST", "/securities", {"symbol": "ACME", "exchange": "NYSE", "name": "Acme"}, expect=201)
    shares = call("POST", "/accounts", {"name": "Shares", "type": "STOCK", "currency": "NYSE::ACME"}, expect=201)["id"]
    gains = call("POST", "/accounts", {"name": "Gains", "type": "INCOME", "currency": "USD"}, expect=201)["id"]
    trade = {"account_id": shares, "cash_account_id": accounts[0]}
    call("POST", "/investments/buy", {**trade, "date": "2026-01-05", "shares": "10", "price": "50"}, expect=201)
    call("POST", "/investments/buy", {**trade, "date": "2026-01-06", "shares": "10", "price": "60"}, expect=201)
    sale = {**trade, "date": "2026-01-07", "shares": "5", "price": "70", "gain_account_id": gains}
    assert call("POST", "/investments/sell", sale, expect=201)["realised_gain"] == "100.00"
    held, = call("GET", "/investments/holdings")["items"]
    assert held["cost"] == "850.00"  # 5 x 50 and 10 x 60, not the average
    made = call("POST", "/reports/investment_portfolio/run", {"options": {"date": "2026-01-31"}})
    html = call.app.state.reports.page("admin@example.com", made["id"]).decode()
    assert "$850.00" in html and "$100.00" in html


def test_the_api_never_loads_the_engine():
    code = "import sys, web.api.app; sys.exit('gnucash' in sys.modules or 'web.engine.book' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[3]).returncode == 0
