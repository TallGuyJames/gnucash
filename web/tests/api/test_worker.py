"""The supervisor and the write path, with several requests in flight at once."""

import asyncio
import os
import signal
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest

from web.api.app import create_app
from web.api.auth import User
from web.api.errors import ApiError

from .conftest import ADMIN, ORIGIN, PEOPLE, headers, transaction

URL = "/api/v1/transactions"
RID = "form-0001"


@asynccontextmanager
async def running(settings, cloudflare):
    app = create_app(settings, cloudflare)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers=headers()) as client:
            client.app = app
            yield client


@pytest.fixture
def scenario(settings, cloudflare):
    def run(test, **changes):
        async def main():
            async with running(replace(settings, **changes), cloudflare) as client:
                await asyncio.wait_for(test(client), 60)

        asyncio.run(main())

    return run


async def until(check):
    async with asyncio.timeout(15):
        while not check():
            await asyncio.sleep(0.02)


async def outcomes(client):
    return [row["outcome"] for row in (await client.get("/api/v1/audit?op=transactions")).json()["items"]]


def lost(response):
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "unavailable"


def test_one_request_at_a_time(scenario, book):
    async def test(client):
        found = await asyncio.gather(
            *(client.post(URL, json=transaction("slow" if n == 0 else f"n{n}")) for n in range(10))
        )
        assert [response.status_code for response in found] == [201] * 10
        assert len({response.json()["id"] for response in found}) == 10
        for n, response in enumerate(found[1:], 1):
            assert response.json()["description"] == f"n{n}"

    scenario(test)
    assert book.count("transactions.create") == 10


@pytest.mark.parametrize("mood, saved", [("crash before", 0), ("crash after", 1)])
def test_crash_fails_the_request_and_never_repeats_it(scenario, book, mood, saved):
    async def test(client):
        lost(await client.post(URL, json=transaction(mood)))
        response = await client.post(URL, json=transaction())  # The next one just works.
        assert response.status_code == 201
        assert await outcomes(client) == ["ok", "unknown"]

    scenario(test)
    assert book.count("open") == 2
    assert book.count("transactions.create") == 2
    assert len(book.transactions()) == saved + 1


def test_engine_failure_is_in_doubt_and_the_worker_is_replaced(scenario, book):
    async def test(client):
        response = await client.post(URL, json=transaction("engine fault", request_id=RID))
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "engine"
        assert (await client.post(URL, json=transaction())).status_code == 201
        assert await outcomes(client) == ["ok", "unknown"]

    scenario(test)
    assert book.count("open") == 2
    assert book.count("transactions.create") == 2


def test_others_in_the_queue_survive_a_crash(scenario):
    async def test(client):
        moods = ["slow", "crash before", "a", "b"]
        found = await asyncio.gather(*(client.post(URL, json=transaction(mood)) for mood in moods))
        assert [response.status_code for response in found] == [201, 503, 201, 201]

    # The last two wait while a new worker starts. A waiting request gives up after `timeout`,
    # without having been sent, and on a busy machine a start can take longer than the usual 3.
    scenario(test, timeout=30)


def test_hung_worker_is_replaced(scenario, book):
    async def test(client):
        first = book.pid()
        lost(await client.post(URL, json=transaction("hang")))
        with pytest.raises(ProcessLookupError):
            os.kill(first, 0)
        assert (await client.post(URL, json=transaction())).status_code == 201
        assert book.pid() != first

    scenario(test, timeout=1)
    assert len(book.transactions()) == 1


def test_idle_worker_that_dies_is_restarted(scenario, book):
    async def test(client):
        os.kill(book.pid(), signal.SIGKILL)
        await until(lambda: book.count("open") == 2)
        assert (await client.get("/api/v1/accounts")).status_code == 200
        assert book.count("open") == 2

    scenario(test)


def test_book_that_cannot_be_opened(scenario, book):
    book.broken.touch()

    async def test(client):
        lost(await client.get("/api/v1/accounts"))
        assert (await client.get("/api/v1/me")).json()["currency"] is None
        assert (await client.get("/healthz")).json() == {"ok": True}
        lost(await client.post(URL, json=transaction()))
        assert await outcomes(client) == []  # It was never sent, so nothing is in doubt.
        book.broken.unlink()
        await until(lambda: book.count("open") == 1)
        assert (await client.post(URL, json=transaction())).status_code == 201

    scenario(test)


def test_long_queue_is_refused(scenario):
    async def test(client):
        client.app.state.worker.QUEUE = 2
        found = await asyncio.gather(*(client.post(URL, json=transaction("slow")) for _ in range(4)))
        assert sorted(response.status_code for response in found) == [201, 201, 503, 503]
        assert await outcomes(client) == ["ok", "ok"]

    scenario(test)


def test_one_person_cannot_fill_the_queue(scenario):
    async def test(client):
        worker = client.app.state.worker
        worker.PER_USER = 3
        client.app.state.db.add_user(ADMIN, PEOPLE["editor"], "editor")
        mine = [asyncio.create_task(client.post(URL, json=transaction("slow"))) for _ in range(5)]
        await until(lambda: worker.waiting == 3)
        assert (await client.post(URL, json=transaction(), headers=headers("editor"))).status_code == 201
        found = [await task for task in mine]
        assert sorted(response.status_code for response in found) == [201, 201, 201, 503, 503]
        refused = next(response for response in found if response.status_code == 503)
        assert "You already have many requests waiting" in refused.text
        assert not worker.asked and worker.waiting == 0
        assert (await client.get("/api/v1/accounts")).status_code == 200

    scenario(test)


def test_a_change_outside_the_write_path_is_never_sent(scenario, book):
    async def test(client):
        worker = client.app.state.worker
        with pytest.raises(ApiError) as caught:
            await worker.call("accounts.create", {"name": "Hidden"}, "a@example.com")
        assert (caught.value.code, caught.value.unknown) == ("internal", False)
        with pytest.raises(ApiError):  # Nor is a read recorded as a change.
            await client.app.state.writer(User("a@example.com", "admin"), "accounts.list", {})
        assert await outcomes(client) == []
        assert (await client.get("/api/v1/audit?email=a@example.com")).json()["items"] == []

    scenario(test)
    assert book.count("accounts") == 0


@pytest.mark.parametrize("mood", ["crash before", "crash after", "engine fault"])
def test_a_change_in_doubt_keeps_what_was_asked(scenario, mood):
    async def test(client):
        sent = transaction(mood)
        await client.post(URL, json=sent)
        await client.post(URL, json=transaction("fine"))
        fine, doubt = (await client.get("/api/v1/audit?op=transactions")).json()["items"]
        assert (doubt["outcome"], doubt["after"]) == ("unknown", None)
        assert doubt["request"]["description"] == mood
        assert [split["value"] for split in doubt["request"]["splits"]] == ["60.00", "-60.00"]
        assert (fine["outcome"], fine["request"]) == ("ok", None)

    scenario(test)


def test_shutdown_waits_for_the_write_in_hand(scenario, book):
    async def test(client):
        task = asyncio.create_task(client.post(URL, json=transaction("slow")))
        await until(lambda: book.count("transactions.create") == 1)
        task.cancel()  # The browser hangs up, and the server stops at the same moment.

    scenario(test)
    assert len(book.transactions()) == 1
    assert book.log()[-1] == "closed cleanly"


def test_hanging_up_does_not_lose_the_audit_row(scenario, book):
    async def test(client):
        task = asyncio.create_task(client.post(URL, json=transaction("slow")))
        await until(lambda: book.count("transactions.create") == 1)
        task.cancel()
        assert (await client.post(URL, json=transaction())).status_code == 201
        assert await outcomes(client) == ["ok", "ok"]

    scenario(test)


# Double submit


def test_same_request_twice_at_once(scenario, book):
    async def test(client):
        body = transaction("slow", request_id=RID)
        found = await asyncio.gather(*(client.post(URL, json=body) for _ in range(5)))
        assert {response.status_code for response in found} == {201}
        assert all(response.json() == found[0].json() for response in found)
        assert (await client.post(URL, json=body)).json() == found[0].json()  # And once more, later.
        assert await outcomes(client) == ["ok"]

    scenario(test)
    assert book.count("transactions.create") == 1


def test_repeat_after_a_restart_of_the_server(scenario, book):
    seen = []

    async def test(client):
        seen.append((await client.post(URL, json=transaction(request_id=RID))).json())

    scenario(test)
    scenario(test)
    assert seen[0] == seen[1]
    assert book.count("transactions.create") == 1


def test_same_id_for_something_else(scenario, book):
    async def test(client):
        slow = asyncio.create_task(client.post(URL, json=transaction("slow", request_id=RID)))
        await until(lambda: book.count("transactions.create") == 1)
        for _ in range(2):  # While the first is running, and after it.
            response = await client.post(URL, json=transaction("Dinner", request_id=RID))
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "conflict"
            await slow

    scenario(test)
    assert book.count("transactions.create") == 1


def test_refused_request_can_be_corrected_with_the_same_id(scenario):
    async def test(client):
        assert (await client.post(URL, json=transaction("refuse", request_id=RID))).status_code == 422
        assert (await client.post(URL, json=transaction("Lunch", request_id=RID))).status_code == 201
        assert await outcomes(client) == ["ok"]

    scenario(test)


def test_retry_after_a_lost_answer_does_not_save_twice(scenario, book):
    async def test(client):
        body = transaction("crash after", request_id=RID)
        lost(await client.post(URL, json=body))
        saved = book.transactions()
        assert len(saved) == 1
        lost(await client.post(URL, json=body))  # The fake crashes again, after finding the first.
        assert book.transactions() == saved
        # The same id stays tied to the same content while its outcome is unknown.
        assert (await client.post(URL, json=transaction("Other", request_id=RID))).status_code == 409

    scenario(test)


def test_saved_but_not_recorded_says_so(scenario, book):
    """app.db fails between the engine's answer and the audit update."""

    async def test(client):
        db = client.app.state.db
        db.con.execute("PRAGMA busy_timeout = 50")
        body = transaction("slow", request_id=RID)
        task = asyncio.create_task(client.post(URL, json=body))
        await until(lambda: book.count("transactions.create") == 1)
        other = sqlite3.connect(client.app.state.settings.data / "app.db", isolation_level=None)
        other.execute("BEGIN IMMEDIATE")
        response = await task
        lost(response)
        assert "saved" in response.json()["error"]["message"]
        # While app.db cannot be written, nothing reaches the engine.
        assert (await client.post(URL, json=transaction())).status_code == 500
        assert book.count("transactions.create") == 1
        other.execute("ROLLBACK")
        assert await outcomes(client) == ["unknown"]
        assert (await client.post(URL, json=body)).status_code == 201
        assert len(book.transactions()) == 1

    scenario(test)


def test_worker_that_keeps_dying_is_not_restarted_without_pause(settings, cloudflare, book):
    fragile = book.path.with_name(book.path.name + ".fragile")
    fragile.touch()

    async def test():
        async with running(settings, cloudflare) as client:
            await until(lambda: client.app.state.worker.failures >= 4)
            await asyncio.sleep(3)
            assert book.count("open") == 4
            fragile.unlink()
            await until(lambda: book.count("open") == 5)
            assert (await client.get("/api/v1/accounts")).status_code == 200
            assert client.app.state.worker.failures == 0

    asyncio.run(test())
