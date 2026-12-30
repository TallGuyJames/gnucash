"""Stopping things half way: the book must be whole, and people must know what happened."""
import errno
import gzip
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.api import supervisor
from web.api.app import create_app
from web.tests.api.conftest import ADMIN, ORIGIN, PEOPLE

from .files import JANUARY, ofx
from .test_bank_api import REPO, SAMPLE, V1, Api, actions, api, bank, real, saved  # noqa: F401


def sample():
    data = SAMPLE.read_bytes()
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


# Whole books

KILL = """
import os, shutil, sys
from fastapi.testclient import TestClient
from pathlib import Path
from web.api import supervisor
from web.api.app import create_app
from web.api.settings import Settings
from web.tests.api.conftest import AUD, Cloudflare, ORIGIN, headers

book, data, upload, step = sys.argv[1:]
die = lambda *args: os._exit(77)
keep, replace, ensure, stop = supervisor._keep, os.replace, supervisor.Supervisor._ensure, supervisor.Supervisor._stop

async def stop_then_die(self):
    await stop(self)
    die()

def keep_then_die(*args):
    keep(*args)
    die()

def replace_then_die(source, target):
    replace(source, target)
    if str(target) == book:
        die()

seen = []
async def ensure_then_die(self):
    await ensure(self)
    seen.append(1)
    if (Path(data) / "replaced").exists():
        die()

if step == "stopped": supervisor.Supervisor._stop = stop_then_die
if step == "copying": supervisor.shutil = type("S", (), {"copy2": staticmethod(die)})
if step == "kept": supervisor._keep = keep_then_die
if step == "swapped": os.replace = replace_then_die
if step == "opened": supervisor.Supervisor._ensure = ensure_then_die
app = create_app(Settings(book=Path(book), data=Path(data), cf_team="example", cf_aud=AUD,
                          admin_email="admin@example.com"), Cloudflare())
with TestClient(app, base_url=ORIGIN) as client:
    client.post("/api/v1/book/import", content=Path(upload).read_bytes(),
                headers=headers(**{"Content-Type": "application/octet-stream"}))
"""


@pytest.mark.parametrize(("step", "accounts"), [
    ("stopped", 0), ("copying", 0), ("kept", 0), ("swapped", 64), ("opened", 64)])
def test_server_killed_while_replacing_the_book(real, cloudflare, tmp_path, step, accounts):
    upload = tmp_path / "upload.gnucash"
    upload.write_bytes(sample())
    done = subprocess.run([sys.executable, "-c", KILL, str(real.book), str(real.data), str(upload), step],
                          cwd=REPO, capture_output=True, text=True)
    assert done.returncode == 77, done.stderr[-2000:]
    app = create_app(real, cloudflare)
    with TestClient(app, base_url=ORIGIN) as client:
        call = Api(client, app)
        assert len(call("GET", "/accounts", role="admin")["items"]) == accounts
        [row] = call("GET", "/audit?op=book.import", role="admin")["items"]
        assert (row["outcome"], row["email"]) == ("unknown", ADMIN)
        call("POST", "/accounts", {"name": "Still works", "type": "BANK"}, 201, "admin")
    if accounts:
        [kept] = (real.data / "replaced").iterdir()
        assert (kept / "book.gnucash").read_bytes()[:16] == b"SQLite format 3\0"
        assert (kept / "uploaded.gnucash").read_bytes() == upload.read_bytes()
    # Nothing private is left lying about after the next start.
    assert [p.name for p in real.book.parent.iterdir() if p.name.startswith(".import-")] == []


def test_disk_full_while_keeping_the_old_book(api, real, monkeypatch):
    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(supervisor.shutil, "copy2", full)
    error = api.upload(sample(), expect=503, role="admin", path="/book/import")["error"]
    assert "not been changed" in error["message"]
    assert api("GET", "/accounts")["items"] == []
    assert api("GET", "/audit?op=book.import", role="admin")["items"] == []  # nothing happened
    monkeypatch.undo()
    assert api.upload(sample(), role="admin", path="/book/import")["accounts"] == 64


def test_new_book_that_will_not_open_gives_the_old_one_back(api, real, monkeypatch):
    """Even with a full disk, and even if the new book left a write-ahead log behind."""
    api("GET", "/accounts")
    worker = api.app.state.worker
    ensure, copies = worker._ensure, []

    async def fail_once():
        if (real.data / "replaced").exists() and not copies:
            copies.append(1)
            for ending in ("-wal", "-shm"):
                Path(f"{real.book}{ending}").write_bytes(b"left over from the new book")

            def full(*_):
                raise OSError(errno.ENOSPC, "No space left on device")
            monkeypatch.setattr(supervisor.shutil, "copy2", full)
            raise supervisor.ApiError("unavailable", supervisor.DOWN)
        await ensure()
    monkeypatch.setattr(worker, "_ensure", fail_once)
    logs = []
    swap = os.replace

    def watch(source, target):
        swap(source, target)
        logs.append(Path(f"{real.book}-wal").exists())
    monkeypatch.setattr(supervisor.os, "replace", watch)
    error = api.upload(sample(), expect=422, role="admin", path="/book/import")["error"]
    assert "could not be opened" in error["message"]
    assert logs == [False, False]  # a log beside the wrong book would be played into it
    assert api("GET", "/accounts")["items"] == []
    api("POST", "/accounts", {"name": "Still works", "type": "BANK"}, 201)


def test_converter_killed_half_way_leaves_no_book(tmp_path):
    """A half-written book would open as an empty one."""
    upload, target = tmp_path / "upload", tmp_path / "new.gnucash"
    upload.write_bytes(sample())
    killed = 0
    for delay in (0, 0.02, 0.05, 0.1):
        process = subprocess.Popen([sys.executable, "-m", "web.engine.convert", "import", str(upload), str(target)],
                                   cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while process.poll() is None and not list(tmp_path.glob(".new.gnucash-*/new.gnucash")):
            time.sleep(0.001)
        time.sleep(delay)
        process.send_signal(signal.SIGKILL)
        process.wait()
        if target.exists():  # it was finished first, so it must be whole
            with sqlite3.connect(target) as con:
                assert con.execute("SELECT count(*) FROM transactions").fetchone()[0] >= 2
            target.unlink()
        else:
            killed += 1
        for folder in tmp_path.glob(".new.gnucash-*"):
            shutil.rmtree(folder)
    assert killed


def test_converter_that_dies_changes_nothing(api, monkeypatch):
    monkeypatch.setattr("web.api.child.sys.executable", "/bin/false")
    assert api.upload(sample(), expect=422, role="admin", path="/book/import")["error"]["field"] == "file"
    monkeypatch.undo()
    assert api("GET", "/audit?op=book.import", role="admin")["items"] == []
    assert api("GET", "/accounts")["items"] == []


def test_a_book_that_needs_too_much_memory(real, cloudflare):
    """Four million bytes of tiny tags need about 330 MB. Within the usual limit they are read."""
    data = gzip.compress(sample().replace(b"</gnc:book>", b"<a/>" * 1_000_000 + b"</gnc:book>"))
    said = {}
    for memory in (256, real.import_memory):
        app = create_app(replace(real, import_memory=memory), cloudflare)
        with TestClient(app, base_url=ORIGIN) as client:
            api = Api(client, app)
            said[memory] = api.upload(data, expect=422, role="admin", path="/book/import")["error"]
            assert api("GET", "/accounts", role="admin")["items"] == []
    assert "GNCWEB_IMPORT_MEMORY" in said[256]["message"] and said[256]["field"] == "file"
    assert "no accounts" in said[real.import_memory]["message"]


def test_engine_lost_just_before_the_swap(api, monkeypatch):
    worker = api.app.state.worker
    request = worker._request

    async def die(op, *args):
        if op == "book.counts" and args[1] == ADMIN and worker.lock.locked() and dying:
            dying.pop()
            os.kill(worker.process.pid, signal.SIGKILL)
        return await request(op, *args)
    replace_book, dying = worker.replace_book, []

    async def replacing(*args):
        dying.append(1)
        return await replace_book(*args)
    monkeypatch.setattr(worker, "_request", die)
    monkeypatch.setattr(worker, "replace_book", replacing)
    error = api.upload(sample(), expect=503, role="admin", path="/book/import")["error"]
    assert "not been replaced" in error["message"]
    assert api("GET", "/audit?op=book.import", role="admin")["items"] == []
    monkeypatch.undo()
    assert api.upload(sample(), role="admin", path="/book/import")["accounts"] == 64


def test_replaced_but_not_recorded_says_so(api, monkeypatch):
    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(api.app.state.db, "finish_write", full)
    error = api.upload(sample(), expect=503, role="admin", path="/book/import")["error"]
    assert "was replaced" in error["message"]
    [row] = api("GET", "/audit?op=book.import", role="admin")["items"]
    assert row["outcome"] == "unknown"
    assert len(api("GET", "/accounts")["items"]) == 64


def test_starting_clears_what_a_killed_server_left(real, cloudflare):
    left = [real.data / "export-abc", real.book.parent / f".import-{real.book.name}-abc"]
    other = real.book.parent / ".import-other.gnucash-abc"  # another server's work in the same folder
    for folder in (*left, other):
        folder.mkdir(parents=True)
        (folder / "upload").write_text("private")
    with TestClient(create_app(real, cloudflare), base_url=ORIGIN):
        assert [folder.exists() for folder in (*left, other)] == [False, False, True]


# Importing statements

@pytest.fixture
def broken(real, cloudflare, book):  # noqa: F811
    app = create_app(replace(real, worker="web.tests.bank.breakable_worker:main"), cloudflare)
    with TestClient(app, base_url=ORIGIN) as client:
        app.state.db.add_user(ADMIN, PEOPLE["editor"], "editor")
        call = Api(client, app)
        for name, kind in (("Checking", "BANK"), ("Food", "EXPENSE")):
            call.ids[name] = call("POST", "/accounts", {"name": name, "type": kind}, 201)["id"]
        call.order = Path(f"{book.path}.fail")
        call.draft = call.fill(call.upload(ofx(JANUARY), account=call.ids["Checking"])["items"][0])
        yield call


def test_engine_dies_while_saving_an_import(broken, book):
    broken.order.write_text("die")
    assert "nothing was added" in broken.confirm(broken.draft, 503)["error"]["message"].lower()
    assert saved(book) == 0
    assert broken("GET", f"/imports/{broken.draft['id']}")["status"] == "review"
    assert len(broken.confirm(broken.draft)["result"]["created"]) == 4
    assert (saved(book), broken.balance()) == (4, "2428.90")


def test_engine_dies_just_after_saving_an_import(broken, book):
    broken.order.write_text("die after saving")
    message = broken.confirm(broken.draft, 503)["error"]["message"]
    assert "were added" in message and "Confirm again" in message
    assert broken("GET", f"/imports/{broken.draft['id']}")["status"] == "confirming"
    assert len(broken.confirm(broken.draft)["result"]["created"]) == 4
    assert saved(book) == 4


@pytest.mark.parametrize("part", ["audit", "draft"])
def test_import_saved_but_not_recorded(bank, book, monkeypatch, part):
    draft = bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0])

    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")
    if part == "audit":
        monkeypatch.setattr(bank.app.state.db, "finish_write", full)
    else:
        monkeypatch.setattr("web.api.bank_store.Imports.finish", full)
    message = bank.confirm(draft, 503)["error"]["message"]
    assert "were added" in message and "Confirm again" in message
    monkeypatch.undo()
    assert len(bank.confirm(draft)["result"]["created"]) == 4
    assert saved(book) == 4


def test_an_import_that_always_fails_can_be_thrown_away(broken, book):
    broken.order.write_text("fault")
    for _ in range(2):
        broken.confirm(broken.draft, 503)
    broken("DELETE", f"/imports/{broken.draft['id']}?version={broken.draft['version']}")
    assert (saved(book), broken("GET", "/imports")["items"]) == (0, [])


def test_engine_dies_just_after_finishing_a_reconciliation(broken):
    broken.confirm(broken.draft)
    path = f"/accounts/{broken.ids['Checking']}/reconcile"
    view = broken("POST", path, {"statement_date": "2026-01-31", "ending_balance": "2428.90"}, 201)
    broken.order.write_text("die after saving")
    broken("POST", f"{path}/finish", {"version": view["version"]}, 503)
    done = broken("POST", f"{path}/finish", {"version": view["version"]})
    assert (done["ending_balance"], done["count"]) == ("2428.90", 4)
    broken("GET", path, expect=404)
    account = broken("GET", f"/accounts/{broken.ids['Checking']}")
    assert account["reconciled_balance"] == "2428.90"


def test_one_of_two_equal_payments_was_already_there(bank, book):
    """The first file held one coffee. The next holds both, without bank ids. The skipped row
    keeps its own match, so the new one must go in."""
    def csv(lines):
        return "Date,Description,Amount\n" + "2026-01-15,Cafe,-4.50\n" * lines
    bank.confirm(bank.fill(bank.upload(csv(1), "a.csv", bank.bank)["items"][0]))
    [draft] = bank.upload(csv(2), "b.csv", bank.bank)["items"]
    assert actions(draft) == ["skip", "add"]
    bank.confirm(bank.fill(draft))
    assert (saved(book), bank.balance()) == (2, "-9.00")


def database(book):
    with sqlite3.connect(book.path) as con:
        return [con.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
                for table in ("transactions", "splits", "slots")]


def renamed(rows, letter="N"):
    return [(day, value, f"{letter}{n}", *rest) for n, (day, value, _, *rest) in enumerate(rows)]


def test_a_bank_that_changes_every_id_adds_nothing_without_a_choice(bank, book):
    bank.confirm(bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]))
    [draft] = bank.upload(ofx(renamed(JANUARY)), account=bank.bank)["items"]
    assert actions(draft) == ["review"] * 4
    assert all(row["match"]["other_id"] for row in draft["rows"])
    assert "change its transaction ids" in "".join(draft["statement"]["warnings"])
    draft = bank.fill(draft)  # accounts alone are not a choice
    assert bank.confirm(draft, 409)["error"]["field"] == "rows.0.action"
    assert saved(book) == 4
    draft = bank("PATCH", f"/imports/{draft['id']}", {
        "version": draft["version"], "rows": [{"row": n, "action": "skip"} for n in range(4)]})
    assert bank.confirm(draft)["result"]["created"] == []
    assert (saved(book), bank.balance()) == (4, "2428.90")


def test_new_ids_confirmed_by_two_people(bank, book):
    """Both files were reviewed before either was in the book, so neither showed a match."""
    drafts = [bank.fill(bank.upload(ofx(rows), account=bank.bank)["items"][0]) for rows in (JANUARY, renamed(JANUARY))]
    bank.confirm(drafts[0])
    assert bank.confirm(drafts[1], 409)["error"]["code"] == "stale"
    fresh = bank("GET", f"/imports/{drafts[1]['id']}")
    assert actions(fresh) == ["review"] * 4
    assert "change its transaction ids" in "".join(fresh["statement"]["warnings"])
    assert saved(book) == 4


@pytest.mark.parametrize("choice", ["add", "match"])
def test_no_choice_gets_a_row_into_a_closed_period(bank, book, choice):
    bank.confirm(bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]))
    [draft] = bank.upload(ofx(renamed(JANUARY)), account=bank.bank)["items"]
    settings = bank("GET", "/settings")
    bank("PATCH", "/settings", {"version": settings["version"], "closed_through": "2026-01-31"}, role="admin")
    draft = bank.fill(draft)
    assert bank.confirm(draft, 409)["error"]["field"] == "rows.0.action"  # still needs a choice
    before = database(book)
    draft = bank.fill(draft, action=choice)
    error = bank.confirm(draft, 409)["error"]
    assert (error["code"], error["field"]) == ("conflict", "rows.0")
    assert error["message"] == "The book is closed through 2026-01-31. Skip this row, or open the period again."
    assert database(book) == before
    draft = bank("GET", f"/imports/{draft['id']}")
    draft = bank("PATCH", f"/imports/{draft['id']}", {
        "version": draft["version"], "rows": [{"row": n, "action": "skip"} for n in range(4)]})
    assert bank.confirm(draft)["result"]["created"] == []
    assert database(book) == before


def test_a_real_equal_payment_with_its_own_id_can_be_added(bank, book):
    bank.confirm(bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]))
    [draft] = bank.upload(ofx([("2026-01-06", "-4.50", "F7", "CORNER CAFE")]), account=bank.bank)["items"]
    assert (actions(draft), draft["statement"]["warnings"]) == (["review"], [])
    bank.confirm(bank.fill(draft, action="add"))
    assert (saved(book), bank.balance()) == (5, "2424.40")
    # Now every id is known, so all of it is recognised without asking.
    [again] = bank.upload(ofx([*JANUARY, ("2026-01-06", "-4.50", "F7", "CORNER CAFE")]))["items"]
    assert actions(again) == ["skip"] * 5


def test_a_changed_amount_cannot_be_matched(bank):
    bank.confirm(bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]))
    [draft] = bank.upload(ofx([("2026-01-09", "-63.10", "F3", "GREEN GROCER")]))["items"]
    assert (draft["rows"][0]["match"]["kind"], draft["rows"][0]["match"]["amount"]) == ("changed", "-62.10")
    body = {"version": draft["version"], "rows": [{"row": 0, "action": "match"}]}
    assert "different" in bank("PATCH", f"/imports/{draft['id']}", body, 422)["error"]["message"]


def test_untouched_imports_expire(bank, book):
    done, old, saving, new = (bank.upload(ofx(JANUARY), account=bank.bank)["items"][0] for _ in range(4))
    bank.confirm(bank.fill(done))
    con = bank.app.state.db.con
    con.execute("UPDATE imports SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id != ?", (new["id"],))
    con.execute("UPDATE imports SET status = 'confirming' WHERE id = ?", (saving["id"],))
    latest = bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]
    assert {item["id"] for item in bank("GET", "/imports")["items"]} == {
        done["id"], saving["id"], new["id"], latest["id"]}
    assert con.execute("SELECT count(*), count(data) FROM import_files").fetchone()[:] == (4, 3)
    assert actions(latest) == ["skip"] * 4  # what was imported is still remembered


def test_card_file_with_purchases_as_positive_is_pointed_out(bank):
    card = bank("POST", "/accounts", {"name": "Visa", "type": "CREDIT"}, 201)["id"]
    text = "Date,Description,Amount\n2026-01-15,Cafe,4.50\n2026-01-16,Shop,20.00\n2026-01-20,Payment,-100.00\n"
    [draft] = bank.upload(text, "card.csv", card)["items"]
    assert any("purchases" in warning for warning in draft["statement"]["warnings"])
    mapping = {**{k: v for k, v in draft["statement"]["csv"]["mapping"].items() if k != "date_format"}, "negate": True}
    draft = bank("PUT", f"/imports/{draft['id']}/options", {"version": draft["version"], "mapping": mapping})
    assert [row["amount"] for row in draft["rows"]] == ["-4.50", "-20.00", "100.00"]
    assert draft["statement"]["warnings"] == []
    [checking] = bank.upload(text, "bank.csv", bank.bank)["items"]
    assert checking["statement"]["warnings"] == []


def test_undo_says_how_much_it_takes_back(bank):
    bank.confirm(bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]))
    path = f"/accounts/{bank.bank}/reconcile"
    view = bank("POST", path, {"statement_date": "2026-01-31", "ending_balance": "2428.90"}, 201)
    bank("POST", f"{path}/finish", {"version": view["version"]})
    past = bank("GET", f"/accounts/{bank.bank}/reconciliations")
    body = {"statement_date": "2026-01-31", "version": past["version"]}
    message = bank("POST", f"/accounts/{bank.bank}/reconciliations/undo", body, 409, "admin")["error"]["message"]
    assert "4 transactions" in message and "more than once" in message
