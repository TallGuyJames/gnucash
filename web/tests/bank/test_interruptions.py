"""Stopping things half way: the book must be whole, and people must know what happened."""
import errno
import gzip
import os
import subprocess
import sys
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
    assert broken("POST", f"{path}/finish", {"version": view["version"]})["ending_balance"] == "2428.90"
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
