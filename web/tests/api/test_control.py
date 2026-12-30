import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.api import maintenance
from web.api.control import ask
from web.api.errors import ApiError

from .conftest import headers, transaction
from .test_engine_e2e import call, real  # noqa: F401  (fixtures)

REPO = Path(__file__).parents[3]


@pytest.fixture
def data(settings):
    return settings.data


def test_check(client, data):
    reply = ask(data, "check", 10)
    assert reply["ok"] and reply["version"]


def test_check_fails_when_the_book_is_not_open(client, app, data, book):
    book.broken.touch()
    app.state.worker.process.kill()
    app.state.worker.process.join()
    reply = ask(data, "check", 10)
    assert not reply["ok"] and "engine" in reply["error"]


def test_check_fails_without_the_ui(client, data, settings):
    (settings.ui / "index.html").unlink()
    assert ask(data, "check", 10)["error"] == "The UI is missing."


def test_nothing_changes_while_a_release_is_tried(client, data, settings, book):
    settings.trial.touch()
    for method, path, body in (
        ("POST", "/transactions", transaction()),
        ("POST", "/users", {"email": "new@example.com", "role": "viewer"}),
        ("PATCH", f"/accounts/{'1' * 32}", {"version": "x", "name": "y"}),
        ("DELETE", f"/transactions/{'1' * 32}?version=x", None),
    ):
        response = client.request(method, f"/api/v1{path}", json=body, headers=headers())
        assert response.status_code == 503 and "being updated" in response.text
    assert client.get("/api/v1/accounts", headers=headers("viewer")).status_code == 200
    assert ask(data, "check", 10)["ok"]
    assert not ask(data, "maintain", 10)["ok"]
    assert book.count("transactions.create") == book.count("scheduled") == 0
    settings.trial.unlink()  # Accepted. No restart is needed.
    assert client.post("/api/v1/transactions", json=transaction(), headers=headers()).status_code == 201


def test_socket_is_private_and_goes_away(app, data):
    data.mkdir()
    (data / "control.sock").write_text("left by a crash")
    with TestClient(app):
        assert (data / "control.sock").stat().st_mode & 0o777 == 0o600
    assert not (data / "control.sock").exists()


@pytest.mark.parametrize("sent", [b"other\n", b"\n", b"\xff\n", b"x" * 5000 + b"\n", b""])
def test_nonsense_is_harmless(client, data, sent):
    with socket.socket(socket.AF_UNIX) as conn:
        folder = os.open(data, os.O_PATH)
        conn.connect(f"/proc/self/fd/{folder}/control.sock")
        os.close(folder)
        conn.sendall(sent)
        conn.shutdown(socket.SHUT_WR)
        reply = conn.recv(1000)
    assert not reply or not json.loads(reply)["ok"]
    assert ask(data, "check", 10)["ok"]


def test_one_failed_step_does_not_stop_the_rest(client, data, monkeypatch):
    done = []

    async def refused(state):
        raise ApiError("invalid", "Not today.")

    async def crashed(state):
        raise RuntimeError("private detail")

    async def fine(state):
        done.append(1)
        return {"ok": True}

    monkeypatch.setattr(maintenance, "STEPS", (refused, crashed, fine))
    reply = ask(data, "maintain", 10)
    assert reply == {
        "ok": False,
        "steps": {
            "refused": {"ok": False, "error": "Not today."},
            "crashed": {"ok": False, "error": "It failed. See the server's log."},
            "fine": {"ok": True},
        },
    }
    assert done == [1]


def test_nobody_can_sign_in_as_maintenance(client):
    response = client.post("/api/v1/users", json={"email": "maintenance", "role": "admin"}, headers=headers())
    assert response.status_code == 422


def test_command_line(data):
    def run(*args, **env):
        command = [sys.executable, "-m", "web.api.control", *args]
        return subprocess.run(command, cwd=REPO, env={**os.environ, **env}, capture_output=True, text=True)

    assert "Use:" in run("other").stderr
    result = run("maintain", GNCWEB_DATA=str(data), GNCWEB_START_TIMEOUT="1")
    assert result.returncode == 1 and "did not answer" in result.stderr


def test_daily_job_waits_for_a_server_that_is_starting(app, data):
    data.mkdir()
    env = {**os.environ, "GNCWEB_DATA": str(data), "GNCWEB_START_TIMEOUT": "60"}
    job = subprocess.Popen([sys.executable, "-m", "web.api.control", "maintain"], cwd=REPO, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)  # fmt: skip
    time.sleep(2)
    assert job.poll() is None
    with TestClient(app):
        out, _ = job.communicate(timeout=30)
    assert "scheduled_transactions" in out


def test_daily_job_with_nothing_due(call, real):  # noqa: F811
    for _ in range(2):  # Repeating it is harmless.
        reply = ask(real.data, "maintain", 60)
        assert reply["ok"], reply
        assert reply["steps"]["scheduled_transactions"] == {"ok": True, "posted": 0, "problems": []}
    assert call("GET", "/audit?email=maintenance")["items"] == []
