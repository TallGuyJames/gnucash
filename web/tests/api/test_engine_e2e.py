"""The API with the real engine worker and a real book, through a real server process where
that matters. Without the engine these fail, unless GNCWEB_TESTS_WITHOUT_ENGINE=1 is set."""

import asyncio
import importlib.util
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from web.api.app import create_app
from web.api.errors import ApiError

from .conftest import ADMIN, ORIGIN, headers, wait_until
from .test_worker import running

if os.environ.get("GNCWEB_TESTS_WITHOUT_ENGINE") == "1":
    pytest.skip("GNCWEB_TESTS_WITHOUT_ENGINE is set", allow_module_level=True)
found = importlib.util.find_spec("gnucash")
if found is None or found.origin is None:  # From the top of the repository, its gnucash folder is found too.
    pytest.fail("The engine is not installed. Source web/env.sh, or set GNCWEB_TESTS_WITHOUT_ENGINE=1.", pytrace=False)

V1 = "/api/v1"
REPO = Path(__file__).parents[3]
CREATE = "import sys; from web.engine.book import Book; Book.create(sys.argv[1]).close()"


@pytest.fixture
def real(settings, book):
    # In its own process: the tests, like the API, never load the engine.
    subprocess.run([sys.executable, "-c", CREATE, str(book.path)], check=True, cwd=REPO, capture_output=True)
    return replace(settings, worker="web.engine.worker:main", timeout=30, start_timeout=60)


@pytest.fixture
def call(real, cloudflare):
    app = create_app(real, cloudflare)
    with TestClient(app, base_url=ORIGIN) as client:

        def call(method, path, body=None, expect=200):
            response = client.request(method, V1 + path, json=body, headers=headers())
            assert response.status_code == expect, response.text
            return response.json()

        call.app, call.client = app, client
        yield call


@pytest.fixture
def accounts(call):
    bank = call("POST", "/accounts", {"name": "Checking", "type": "BANK", "currency": "USD"}, expect=201)
    food = call("POST", "/accounts", {"name": "Food", "type": "EXPENSE"}, expect=201)
    return bank["id"], food["id"]


def lunch(accounts, value="60.00", **extra):
    bank, food = accounts
    splits = [{"account_id": food, "value": value}, {"account_id": bank, "value": f"-{value}"}]
    return {"date": "2026-01-31", "description": "Lunch", "currency": "USD", "splits": splits, **extra}


def saved(book) -> int:
    with sqlite3.connect(f"file:{book.path}?mode=ro", uri=True) as con:
        return con.execute("SELECT count(*) FROM transactions").fetchone()[0]


def test_book_and_accounts(call, accounts):
    assert call("GET", "/book")["currency"] == "USD"
    assert "EUR" in {item["code"] for item in call("GET", "/currencies")["items"]}
    bank, food = accounts
    assert {item["id"] for item in call("GET", "/accounts")["items"]} == {bank, food}
    made = call("GET", f"/accounts/{food}")
    inside = call("POST", "/accounts", {"name": "Fruit", "type": "EXPENSE", "parent_id": food}, expect=201)
    assert inside["full_name"].endswith("Fruit") and inside["parent_id"] == food
    moved = call("PATCH", f"/accounts/{inside['id']}", {"version": inside["version"], "parent_id": None})
    assert moved["parent_id"] is None
    call("PATCH", f"/accounts/{inside['id']}", {"version": inside["version"], "name": "X"}, expect=409)
    call("DELETE", f"/accounts/{inside['id']}?version={moved['version']}")
    call("GET", f"/accounts/{inside['id']}", expect=404)
    assert call("GET", f"/accounts/{food}") == made


def test_transaction_life(call, accounts):
    bank, food = accounts
    made = call("POST", "/transactions", lunch(accounts), expect=201)
    path = f"/transactions/{made['id']}"
    assert sorted(split["value"] for split in made["splits"]) == ["-60.00", "60.00"]
    assert call("GET", f"/accounts/{bank}")["balance"] == "-60.00"

    splits = [{**split, "value": split["value"].replace("60", "75"), "amount": None} for split in made["splits"]]
    changed = call("PATCH", path, {"version": made["version"], "num": "7", "splits": splits})
    assert (changed["num"], changed["description"]) == ("7", "Lunch")
    assert {split["id"] for split in changed["splits"]} == {split["id"] for split in made["splits"]}
    same = call("PATCH", path, {"version": changed["version"], "splits": changed["splits"]})
    assert same == changed
    assert call("PATCH", path, {"version": made["version"], "num": "8"}, expect=409)["error"]["code"] == "stale"

    void = call("POST", f"{path}/void", {"version": changed["version"], "reason": "Entered twice"})
    assert (void["void"], void["void_reason"]) == (True, "Entered twice")
    assert call("GET", f"/accounts/{food}")["balance"] == "0.00"
    back = call("POST", f"{path}/unvoid", {"version": void["version"]})
    assert call("GET", f"/accounts/{food}")["balance"] == "75.00"
    call("DELETE", f"{path}?version={back['version']}")
    call("GET", path, expect=404)
    call("DELETE", f"{path}?version={back['version']}", expect=404)

    rows = call("GET", f"/audit?object_id={made['id']}")["items"]
    assert [row["op"].split(".")[1] for row in rows] == ["delete", "unvoid", "void", "update", "update", "create"]
    assert all(row["outcome"] == "ok" for row in rows)
    for later, earlier in zip(rows, rows[1:]):
        assert later["before"] == earlier["after"]


def test_refused_transactions_change_nothing(call, accounts, book):
    uneven = lunch(accounts)
    uneven["splits"][0]["value"] = "60.01"
    assert call("POST", "/transactions", uneven, expect=422)["error"]["field"] == "splits"
    call("POST", "/transactions", lunch(accounts, "60.005"), expect=422)
    lost = lunch(accounts)
    lost["splits"][0]["account_id"] = "0" * 32
    assert call("POST", "/transactions", lost, expect=422)["error"]["field"] == "splits.0.account_id"
    assert saved(book) == 0
    assert call("GET", "/audit?op=transactions")["items"] == []


def test_register_and_search(call, accounts):
    bank, _ = accounts
    for day in range(1, 6):
        body = lunch(accounts, f"{day}.10", date=f"2026-01-0{day}", description=f"Meal {day}")
        call("POST", "/transactions", body, expect=201)
    rows, cursor = [], ""
    while cursor is not None:
        page = call("GET", f"/accounts/{bank}/register?limit=2" + (f"&cursor={cursor}" if cursor else ""))
        rows += page["items"]
        cursor = page["next_cursor"]
    assert [row["transaction"]["description"] for row in rows] == [f"Meal {day}" for day in (5, 4, 3, 2, 1)]
    assert [row["running_balance"] for row in rows] == ["-15.50", "-10.40", "-6.30", "-3.20", "-1.10"]
    assert {row["transfer_label"] for row in rows} == {"Food"}
    found = call("GET", "/search?text=meal&date_from=2026-01-02&amount_max=4.10")["items"]
    assert [item["description"] for item in found] == ["Meal 4", "Meal 3", "Meal 2"]


def test_same_request_twice_at_once(real, cloudflare, book):
    async def test():
        async with running(real, cloudflare) as client:
            made = []
            for name, kind in (("Checking", "BANK"), ("Food", "EXPENSE")):
                response = await client.post(f"{V1}/accounts", json={"name": name, "type": kind})
                made.append(response.json()["id"])
            body = lunch(made, request_id="form-0001")
            found = await asyncio.gather(*(client.post(f"{V1}/transactions", json=body) for _ in range(5)))
            assert {response.status_code for response in found} == {201}
            assert len({response.json()["id"] for response in found}) == 1

    asyncio.run(test())
    assert saved(book) == 1


def test_killed_worker_comes_back_with_the_book(call, accounts, book):
    made = call("POST", "/transactions", lunch(accounts), expect=201)
    worker = call.app.state.worker
    old = worker.process.pid
    os.kill(old, signal.SIGKILL)
    wait_until(lambda: worker.process and worker.process.pid != old and not worker.lock.locked(), 30)
    assert call("GET", f"/transactions/{made['id']}") == made
    call("POST", "/transactions", lunch(accounts), expect=201)
    assert saved(book) == 2


def test_retry_after_a_lost_answer_does_not_save_twice(call, accounts, book):
    """Forget the API's own record, as if its answer had been lost. The engine still knows."""
    body = lunch(accounts, request_id="form-0002")
    first = call("POST", "/transactions", body, expect=201)
    call.app.state.db.con.execute("UPDATE idempotency SET result = NULL")
    assert call("POST", "/transactions", body, expect=201) == first
    assert saved(book) == 1


def test_every_operation_is_marked(call, accounts, book):
    """Each operation of every domain, with the real engine: one that may change the book is
    refused outside the write path, before it is sent."""
    code = (
        "import json; from web.engine import registry; "
        "print(json.dumps({name: registry.is_write(name) for name in registry.load_ops()}))"
    )
    found = subprocess.run([sys.executable, "-c", code], check=True, cwd=REPO, capture_output=True, text=True)
    marks = json.loads(found.stdout.splitlines()[-1])
    assert marks["transactions.create"] and not marks["transactions.list"]
    worker = call.app.state.worker
    assert worker.writes == {name for name, write in marks.items() if write}
    changing = ("create", "update", "delete", "void", "unvoid", "post", "unpost", "process", "apply", "run", "set", "add")
    assert [n for n, write in marks.items() if not write and n.split(".")[1].split("_")[0] in changing] == []
    before = saved(book)
    for name in worker.writes:
        with pytest.raises(ApiError) as caught:
            call.client.portal.call(worker.call, name, {}, "admin@example.com")
        assert caught.value.code == "internal", name
    assert saved(book) == before


def test_whole_server(real, book, tmp_path):
    """python3 -m web.api, as systemd runs it: serve, back up while running, stop, restore."""
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        port = found.getsockname()[1]
    env = {
        **{key: value for key, value in os.environ.items() if not key.startswith("GNCWEB_")},
        "GNCWEB_BOOK": str(book.path),
        "GNCWEB_DATA": str(real.data),
        "GNCWEB_DEV_USER": ADMIN,
        "GNCWEB_PORT": str(port),
        "GNCWEB_UI": str(real.ui),
        "GNCWEB_BACKUPS": str(tmp_path / "backups"),
    }
    address = f"http://127.0.0.1:{port}"

    def serve():
        process = subprocess.Popen([sys.executable, "-m", "web.api"], cwd=REPO, env=env, stderr=subprocess.PIPE)
        for _ in range(300):
            try:
                assert httpx.get(f"{address}/healthz").json() == {"ok": True}
                return process
            except httpx.TransportError:
                assert process.poll() is None, process.stderr.read()
                time.sleep(0.1)
        raise AssertionError("the server did not start")

    def stop(process):
        process.send_signal(signal.SIGTERM)
        _, log = process.communicate(timeout=30)
        assert b"did not close cleanly" not in log and b"Traceback" not in log, log
        with sqlite3.connect(book.path) as con:
            assert con.execute("SELECT count(*) FROM gnclock").fetchone() == (0,)

    with httpx.Client(base_url=address + V1, headers={"Origin": address}, timeout=30) as client:
        server = serve()
        try:
            made = [
                client.post("/accounts", json={"name": name, "type": kind}).json()["id"]
                for name, kind in (("Checking", "BANK"), ("Food", "EXPENSE"))
            ]
            assert client.post("/transactions", json=lunch(made)).status_code == 201
            backup = [REPO / "web" / "deploy" / "backup.sh"]
            subprocess.run(backup, env=env, check=True)
            assert client.post("/transactions", json=lunch(made, "5.00")).status_code == 201
        finally:
            stop(server)
        assert saved(book) == 2

        [copy] = [path for path in (tmp_path / "backups").iterdir() if path.name[0] != "."]
        book.path.write_bytes((copy / "book.gnucash").read_bytes())
        server = serve()
        try:
            assert client.get(f"/accounts/{made[0]}").json()["balance"] == "-60.00"
        finally:
            stop(server)
