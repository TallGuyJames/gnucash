import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from web.api import maintenance
from web.api.control import ask
from web.api.errors import ApiError

from .conftest import headers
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


def test_socket_is_private_and_goes_away(app, data):
    from fastapi.testclient import TestClient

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
    result = run("maintain", GNCWEB_DATA=str(data))
    assert result.returncode == 1 and "did not answer" in result.stderr


def test_daily_job_with_the_real_engine(call, real):  # noqa: F811
    for _ in range(2):  # Repeating it is harmless.
        reply = ask(real.data, "maintain", 60)
        assert reply["ok"], reply
        assert reply["steps"]["scheduled_transactions"]["posted"] == 0
    rows = call("GET", "/audit?email=maintenance")["items"]
    assert [row["op"] for row in rows] == ["scheduled.run_automatic"] * 2
