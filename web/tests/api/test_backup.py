import os
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

from web.api.db import Database

SCRIPT = Path(__file__).parents[2] / "deploy" / "backup.sh"


@pytest.fixture
def env(tmp_path):
    book = sqlite3.connect(tmp_path / "book.gnucash")
    book.executescript("CREATE TABLE books (guid); INSERT INTO books VALUES ('a');")
    book.close()
    (tmp_path / "data").mkdir()
    return {
        **os.environ,
        "GNCWEB_BOOK": str(tmp_path / "book.gnucash"),
        "GNCWEB_DATA": str(tmp_path / "data"),
        "GNCWEB_BACKUPS": str(tmp_path / "backups"),
        "GNCWEB_BACKUPS_KEEP": "2",
    }


@pytest.fixture
def db(env):
    db = Database(Path(env["GNCWEB_DATA"]) / "app.db")
    db.seed_admin("a@example.com")
    yield db
    db.close()


def backup(env):
    return subprocess.run([SCRIPT], env=env, capture_output=True, text=True)


def saved(env):
    return sorted(path for path in Path(env["GNCWEB_BACKUPS"]).iterdir() if path.name[0] != ".")


def test_snapshot_of_a_live_database(env, db):
    """The new user is still only in the write-ahead log, which a plain copy would miss."""
    db.add_user("a@example.com", "b@example.com", "viewer")
    result = backup(env)
    assert result.returncode == 0, result.stderr
    [folder] = saved(env)
    assert folder.stat().st_mode & 0o077 == 0
    with sqlite3.connect(folder / "app.db") as copy:
        assert copy.execute("SELECT count(*) FROM users").fetchone() == (2,)
    assert subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=folder).returncode == 0


def test_old_backups_go_and_other_files_stay(env, db):
    folder = Path(env["GNCWEB_BACKUPS"])
    for name in ("20200101T000000Z", "20200102T000000Z", "20200103T000000Z", "keep-me"):
        (folder / name).mkdir(parents=True)
    assert backup(env).returncode == 0
    names = [path.name for path in saved(env)]
    assert names[0] == "20200103T000000Z" and names[-1] == "keep-me" and len(names) == 3


@pytest.mark.parametrize("problem", ["missing", "damaged", "empty", "keep"])
def test_failed_backup_removes_nothing(env, db, problem):
    folder = Path(env["GNCWEB_BACKUPS"])
    for day in (1, 2, 3):
        (folder / f"2020010{day}T000000Z").mkdir(parents=True)
    book = Path(env["GNCWEB_BOOK"])
    if problem == "missing":
        book.unlink()
    elif problem == "damaged":
        book.write_bytes(b"not a database" * 1000)
    elif problem == "empty":
        book.write_bytes(b"")
    else:
        env["GNCWEB_BACKUPS_KEEP"] = "0"
    assert backup(env).returncode != 0
    assert len(saved(env)) == 3
    if problem == "missing":
        assert not book.exists()


def test_backup_finishes_while_the_book_keeps_changing(env, db):
    con = sqlite3.connect(env["GNCWEB_BOOK"], isolation_level=None, check_same_thread=False, timeout=10)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = OFF")
    con.execute("BEGIN")
    con.executemany("INSERT INTO books VALUES (randomblob(3000))", [()] * 15000)
    con.execute("COMMIT")
    stop = threading.Event()

    def write():
        while not stop.wait(0.001):
            con.execute("INSERT INTO books VALUES ('b')")

    writer = threading.Thread(target=write)
    writer.start()
    try:
        result = subprocess.run([SCRIPT], env=env, capture_output=True, text=True, timeout=20)
    finally:
        stop.set()
        writer.join()
        con.close()
    assert result.returncode == 0, result.stderr
    [folder] = saved(env)
    with sqlite3.connect(folder / "book.gnucash") as copy:
        assert copy.execute("SELECT count(*) FROM books").fetchone()[0] > 15000


def test_second_folder(env, db, tmp_path):
    """The copy is checked, and old ones there go too."""
    second = tmp_path / "elsewhere"
    env["GNCWEB_BACKUPS_COPY"] = str(second)
    result = backup(env)  # A disk that is not mounted must not look like a good copy.
    assert result.returncode != 0 and "elsewhere" in result.stderr
    assert not second.exists() and len(saved(env)) == 1

    for path in saved(env):  # Names are to the second.
        path.rename(path.with_name("20200101T000000Z"))
    for day in (1, 2):
        (second / f"2020010{day}T000000Z").mkdir(parents=True)
    result = backup(env)
    assert result.returncode == 0, result.stderr
    old, new = sorted(path.name for path in second.iterdir() if path.name[0] != ".")
    assert (old, new) == ("20200102T000000Z", saved(env)[-1].name)
    assert subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=second / new).returncode == 0


def test_failed_backup_leaves_no_half_copy(env, db, tmp_path):
    """On a full disk it would take the room that the server needs."""
    (tmp_path / "bin").mkdir()
    copy = tmp_path / "bin" / "cp"
    copy.write_text('#!/bin/sh\necho half >"$5/book.gnucash"\nexit 1\n')
    copy.chmod(0o755)
    result = backup({**env, "PATH": f"{copy.parent}:{env['PATH']}"})
    assert result.returncode == 1
    assert [path.name for path in Path(env["GNCWEB_BACKUPS"]).iterdir()] == [".lock"]
