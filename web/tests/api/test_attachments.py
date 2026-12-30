import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from web.api import files, maintenance

from .conftest import headers, transaction

URL = "/api/v1/attachments"
PDF = b"%PDF-1.7 a receipt"
RAW = {"Content-Type": "application/octet-stream"}
BACKUP = Path(__file__).parents[2] / "deploy" / "backup.sh"


@pytest.fixture
def on(client):
    made = client.post("/api/v1/transactions", json=transaction(), headers=headers()).json()
    return {"kind": "transaction", "object_id": made["id"]}


def add(client, on, content=PDF, name="Receipt.pdf", role="editor", **extra):
    return client.post(URL, params=on | {"name": name} | extra, content=content, headers=headers(role, **RAW))


def names(client, on):
    return [item["name"] for item in client.get(URL, params=on, headers=headers("viewer")).json()["items"]]


def fetch(client, id, role="viewer"):
    return client.get(f"{URL}/{id}/file", headers=headers(role))


def test_add_read_and_remove(client, on, settings):
    made = add(client, on, name="Café 7/8 \u202e.pdf")
    assert made.status_code == 201, made.text
    id = made.json()["id"]
    assert (made.json()["size"], made.json()["email"]) == (len(PDF), "editor@example.com")
    assert add(client, on, name="again.pdf").json() == made.json()  # a retry adds nothing
    assert names(client, on) == ["Café 7/8 \u202e.pdf"]
    got = fetch(client, id)
    assert (got.content, got.headers["content-type"]) == (PDF, "application/pdf")
    assert got.headers["content-disposition"] == "inline; filename*=UTF-8''Caf%C3%A9%207%2F8%20%E2%80%AE.pdf"
    assert got.headers["x-content-type-options"] == "nosniff" and got.headers["cache-control"] == "no-store"
    assert client.delete(f"{URL}/{id}", headers=headers("editor")).json() == {"deleted": True}
    assert names(client, on) == [] and fetch(client, id).status_code == 404
    log = client.get("/api/v1/audit", params={"op": "attachments"}, headers=headers()).json()["items"]
    assert [(e["op"], e["object_id"]) for e in log] == [
        ("attachments.delete", on["object_id"]), ("attachments.add", on["object_id"])]  # fmt: skip


@pytest.mark.parametrize("content", [
    b"<!doctype html><script>alert(1)</script>", b"<svg xmlns='http://www.w3.org/2000/svg' onload='x()'/>",
    b"plain", b" %PDF-1.7", b"PK\x03\x04"])  # fmt: skip
def test_what_could_run_is_only_saved(client, on, content):
    """Told by content, so a page called Receipt.pdf is not shown either."""
    got = fetch(client, add(client, on, content).json()["id"])
    assert got.headers["content-type"] == "application/octet-stream"
    assert got.headers["content-disposition"].startswith("attachment;")
    assert "script-src" not in got.headers["content-security-policy"]
    assert got.headers["content-security-policy"].startswith("default-src 'none'")


def test_who_may_do_what(client, on):
    id = add(client, on).json()["id"]
    assert add(client, on, b"other", role="viewer").status_code == 403
    assert client.delete(f"{URL}/{id}", headers=headers("viewer")).status_code == 403
    assert client.get(f"{URL}/{id}/file").status_code == 401
    assert client.post(URL, params=on | {"name": "x"}, content=PDF,
                       headers=headers("editor", **RAW, Origin="https://evil.example")).status_code == 403  # fmt: skip
    assert names(client, on) == ["Receipt.pdf"]


def test_refusals_store_nothing(client, on, settings, monkeypatch):
    missing = {"kind": "transaction", "object_id": "f" * 32}
    assert add(client, missing).status_code == 404
    assert add(client, on, kind="account").status_code == 422
    assert add(client, on, object_id="../../etc/passwd").status_code == 422
    assert add(client, on, name="").status_code == add(client, on, name="a\nb").status_code == 422
    assert add(client, on, b"").status_code == 422
    assert add(client, on, b"x" * (settings.max_upload + 1)).status_code == 413
    assert client.post(URL, params=on | {"name": "x"}, json={}, headers=headers("editor")).status_code == 422
    monkeypatch.setattr(files, "KEEP_FREE", 1 << 60)
    assert add(client, on).status_code == 503
    assert not files.folder(settings.data).exists() or not list(files.folder(settings.data).iterdir())
    assert names(client, on) == []


def test_daily_job_removes_only_old_unused_files(client, app, on, settings):
    kept, gone, new = (add(client, on, content).json()["id"] for content in (b"kept", b"gone", b"new"))
    for id in (gone, new):
        client.delete(f"{URL}/{id}", headers=headers("editor"))
    old = time.time() - files.GRACE - 60
    for content in (b"kept", b"gone"):
        name = files.save(settings.data, content)
        os.utime(files.folder(settings.data) / name, (old, old))
    assert client.portal.call(maintenance.unused_files, app.state) == {"ok": True, "removed": 1}
    assert {p.read_bytes() for p in files.folder(settings.data).iterdir()} == {b"kept", b"new"}
    assert fetch(client, kept).content == b"kept"


def test_backup_keeps_each_file_once_and_notices_damage(client, on, settings, tmp_path):
    import sqlite3
    book = tmp_path / "copy.gnucash"
    with sqlite3.connect(book) as con:
        con.executescript("CREATE TABLE books (guid);")
    into = tmp_path / "backups"
    env = {**os.environ, "GNCWEB_BOOK": str(book), "GNCWEB_DATA": str(settings.data), "GNCWEB_BACKUPS": str(into)}

    def backup():
        time.sleep(1.1)  # backups are named by the second
        return subprocess.run([BACKUP], env=env, capture_output=True, text=True, timeout=30)

    first = add(client, on).json()["id"]
    assert backup().returncode == 0
    [copy] = (into / "files").iterdir()
    stamp = copy.stat().st_mtime_ns
    assert copy.read_bytes() == PDF and copy.stat().st_mode & 0o077 == 0
    client.delete(f"{URL}/{first}", headers=headers("editor"))
    add(client, on, b"second")
    assert backup().returncode == 0
    assert copy.stat().st_mtime_ns == stamp and len(list((into / "files").iterdir())) == 2
    add(client, on, b"third")
    broken = files.folder(settings.data) / files.save(settings.data, b"third")
    broken.write_bytes(b"thir")
    add(client, on, b"fourth")

    def books():
        return len(list(into.glob("2*")))

    result = backup()
    assert result.returncode and "Damaged" in result.stderr
    assert books() == 3  # The book is saved all the same, and so are the other files.
    assert {p.read_bytes() for p in (into / "files").iterdir()} == {PDF, b"second", b"fourth"}
    broken.unlink()
    result = backup()
    assert result.returncode and "missing" in result.stderr and books() == 4
    os.mkfifo(broken)
    result = backup()
    assert result.returncode and "missing" in result.stderr and books() == 5


def test_a_file_sent_again_during_the_daily_job_stays(tmp_path, monkeypatch):
    """The upload lands after the job has looked at the date of the old, unused copy."""
    name = files.save(tmp_path, PDF)
    path = files.folder(tmp_path) / name
    old = time.time() - files.GRACE - 60
    os.utime(path, (old, old))
    upload = threading.Thread(target=files.save, args=(tmp_path, PDF))
    unlink = Path.unlink

    def late(self, **options):
        if self.name == name:
            upload.start()
            upload.join(1)
        unlink(self, **options)

    monkeypatch.setattr(Path, "unlink", late)
    files.remove_unused(tmp_path, set())
    upload.join(10)
    assert path.read_bytes() == PDF


def test_a_download_is_not_held_in_memory(client, on, settings, monkeypatch):
    big = PDF + bytes(5_000_000)
    id = add(client, on, big).json()["id"]
    monkeypatch.setattr(Path, "read_bytes", lambda path: pytest.fail("read whole"))
    got = fetch(client, id)
    assert got.content == big and got.headers["content-disposition"].startswith("inline;")
    assert got.headers["cache-control"] == "no-store" and got.headers["content-type"] == "application/pdf"
