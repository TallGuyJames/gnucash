"""Reconciling, importing and moving whole books through the real API and worker."""
import asyncio
import gzip
import importlib.util
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import zlib
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.api.app import create_app
from web.tests.api.conftest import ADMIN, ORIGIN, PEOPLE, headers, wait_until
from web.tests.api.test_worker import running

from .files import JANUARY, ofx

if importlib.util.find_spec("gnucash") is None:
    pytest.skip("the engine is not installed; source web/env.sh", allow_module_level=True)

V1 = "/api/v1"
REPO = Path(__file__).parents[3]
SAMPLE = REPO / "doc/examples/reg_doc_example.gnucash"
CREATE = "import sys; from web.engine.book import Book; Book.create(sys.argv[1]).close()"


@pytest.fixture
def real(settings, book):
    subprocess.run([sys.executable, "-c", CREATE, str(book.path)], check=True, cwd=REPO, capture_output=True)
    return replace(settings, worker="web.engine.worker:main", timeout=30, start_timeout=60)


class Api:
    def __init__(self, client, app):
        self.client, self.app, self.ids = client, app, {}

    def __call__(self, method, path, body=None, expect=200, role="editor"):
        response = self.client.request(method, V1 + path, json=body, headers=headers(role))
        assert response.status_code == expect, response.text
        return response.json()

    def upload(self, data, name="statement.ofx", account=None, expect=201, role="editor", path="/imports"):
        params = {"filename": name} | ({"account_id": account} if account else {})
        response = self.client.post(V1 + path, params=params, content=data,
                                    headers=headers(role, **{"Content-Type": "application/octet-stream"}))
        assert response.status_code == expect, response.text
        return response.json()

    def balance(self, name="Checking"):
        return self("GET", f"/accounts/{self.ids[name]}")["balance"]

    def fill(self, draft, name="Food", action=None):
        """Choose an account for every row that needs one."""
        rows = [{"row": r["row"], "account_id": self.ids[name]} | ({"action": action} if action else {})
                for r in draft["rows"] if not r["problem"]]
        return self("PATCH", f"/imports/{draft['id']}", {"version": draft["version"], "rows": rows})

    def confirm(self, draft, expect=200):
        return self("POST", f"/imports/{draft['id']}/confirm", {"version": draft["version"]}, expect)


@pytest.fixture
def api(real, cloudflare):
    app = create_app(real, cloudflare)
    with TestClient(app, base_url=ORIGIN) as client:
        for role in ("viewer", "editor"):
            app.state.db.add_user(ADMIN, PEOPLE[role], role)
        yield Api(client, app)


@pytest.fixture
def bank(api):
    for name, kind in (("Checking", "BANK"), ("Food", "EXPENSE"), ("Pay", "INCOME"), ("Fees", "EXPENSE")):
        api.ids[name] = api("POST", "/accounts", {"name": name, "type": kind}, 201)["id"]
    api.bank = api.ids["Checking"]
    return api


def saved(book) -> int:
    with sqlite3.connect(f"file:{book.path}?mode=ro", uri=True) as con:
        return con.execute("SELECT count(*) FROM transactions").fetchone()[0]


def actions(draft):
    return [row["action"] for row in draft["rows"]]


# Importing

def test_import_ofx_twice_then_overlapping(bank, book):
    [draft] = bank.upload(ofx(JANUARY))["items"]
    assert (draft["status"], draft["account_id"], draft["statement"]["format"]) == ("review", None, "ofx")
    assert bank.confirm(draft, 422)["error"]["field"] == "account_id"
    draft = bank("PUT", f"/imports/{draft['id']}/options", {"version": draft["version"], "account_id": bank.bank})
    assert actions(draft) == ["add"] * 4
    assert bank.confirm(draft, 422)["error"]["field"] == "rows.0.account_id"
    assert saved(book) == 0
    done = bank.confirm(bank.fill(draft))
    assert (done["status"], len(done["result"]["created"]), bank.balance()) == ("done", 4, "2428.90")
    assert bank.confirm(done) == done  # pressing it again
    assert saved(book) == 4

    # The same file. The account is known now, and so are all the rows.
    [again] = bank.upload(ofx(JANUARY))["items"]
    assert (again["account_id"], actions(again)) == (bank.bank, ["skip"] * 4)
    assert again["imported_before"]["by"] == PEOPLE["editor"]
    assert bank.confirm(again)["result"]["created"] == []

    # Half old, half new, with a third coffee on the same day as the twins.
    extra = [*JANUARY[1:], ("2026-01-05", "-4.50", "F9", "CORNER CAFE"), ("2026-02-02", "-8.00", "F8", "CORNER CAFE")]
    [overlap] = bank.upload(ofx(extra))["items"]
    # One coffee of the 5th is not in this file, so the new one could be it under another id.
    assert actions(overlap) == ["skip"] * 3 + ["review", "add"]
    assert overlap["statement"]["warnings"] == []
    assert [r["suggested_account_id"] for r in overlap["rows"][3:]] == [bank.ids["Food"]] * 2
    bank.confirm(overlap, 409)
    overlap = bank("PATCH", f"/imports/{overlap['id']}",
                   {"version": overlap["version"], "rows": [{"row": 3, "action": "add"}]})
    bank.confirm(overlap)
    assert (saved(book), bank.balance()) == (6, "2416.40")

    rows = bank("GET", "/audit?op=import.confirm", role="admin")["items"]
    assert len(rows) == 3 and all(r["object_id"] == bank.bank and r["outcome"] == "ok" for r in rows)
    assert [i["status"] for i in bank("GET", "/imports")["items"]] == ["done"] * 3
    data = bank.app.state.db.con.execute("SELECT count(data) FROM import_files").fetchone()[0]
    assert data == 0  # uploads are not kept once they are used


def test_import_survives_a_restart(real, cloudflare, book):
    made = {}
    for step in ("upload", "confirm", "check"):
        app = create_app(real, cloudflare)
        with TestClient(app, base_url=ORIGIN) as client:
            api = Api(client, app)
            if step == "upload":
                app.state.db.add_user(ADMIN, PEOPLE["editor"], "editor")
                for name, kind in (("Checking", "BANK"), ("Food", "EXPENSE")):
                    made[name] = api("POST", "/accounts", {"name": name, "type": kind}, 201)["id"]
                api.ids = made
                draft = api.fill(api.upload(ofx(JANUARY), account=made["Checking"])["items"][0])
            elif step == "confirm":
                assert api("GET", f"/imports/{draft['id']}") == draft
                api.confirm(draft)
            else:
                api.ids = made
                assert api.balance() == "2428.90"
                assert actions(api.upload(ofx(JANUARY))["items"][0]) == ["skip"] * 4


def test_entered_by_hand(bank, book):
    splits = [{"account_id": bank.ids["Food"], "value": "62.10"}, {"account_id": bank.bank, "value": "-62.10"}]
    bank("POST", "/transactions", {"date": "2026-01-07", "description": "Groceries", "splits": splits}, 201)
    [draft] = bank.upload(ofx(JANUARY), account=bank.bank)["items"]
    assert actions(draft) == ["add", "add", "review", "add"]
    draft = bank.fill(draft)
    assert bank.confirm(draft, 409)["error"]["field"] == "rows.2.action"
    draft = bank("PATCH", f"/imports/{draft['id']}", {"version": draft["version"], "rows": [{"row": 2, "action": "match"}]})
    done = bank.confirm(draft)
    assert (len(done["result"]["created"]), len(done["result"]["matched"]), saved(book)) == (3, 1, 4)
    assert bank.balance() == "2428.90"
    assert actions(bank.upload(ofx(JANUARY))["items"][0]) == ["skip"] * 4


def test_the_answer_is_lost(bank, book):
    """The engine saved the rows, but the server never heard. Confirming again settles it."""
    [draft] = bank.upload(ofx(JANUARY), account=bank.bank)["items"]
    draft = bank.fill(draft)
    first = bank.confirm(draft)
    con = bank.app.state.db.con
    con.execute("UPDATE imports SET status = 'confirming', result = NULL")
    con.execute("UPDATE idempotency SET result = NULL")
    con.execute("DELETE FROM import_splits")
    body = {"version": draft["version"], "rows": [{"row": 0, "action": "skip"}]}
    bank("PATCH", f"/imports/{draft['id']}", body, 409)
    bank("DELETE", f"/imports/{draft['id']}?version={draft['version']}", expect=409)
    assert bank.confirm(draft)["result"] == first["result"]
    assert saved(book) == 4


def test_two_people_confirm_the_same_file(bank, book):
    drafts = [bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]) for _ in range(2)]
    bank.confirm(drafts[0])
    assert bank.confirm(drafts[1], 409)["error"]["code"] == "stale"
    fresh = bank("GET", f"/imports/{drafts[1]['id']}")
    assert (fresh["status"], actions(fresh)) == ("review", ["skip"] * 4)
    assert saved(book) == 4


def test_double_click(real, cloudflare, book):
    async def test():
        async with running(real, cloudflare) as client:
            ids = [(await client.post(f"{V1}/accounts", json={"name": n, "type": k})).json()["id"]
                   for n, k in (("Checking", "BANK"), ("Food", "EXPENSE"))]
            made = await client.post(f"{V1}/imports", params={"filename": "a.ofx", "account_id": ids[0]},
                                     content=ofx(JANUARY), headers={"Content-Type": "application/octet-stream"})
            draft = made.json()["items"][0]
            rows = [{"row": n, "account_id": ids[1]} for n in range(4)]
            draft = (await client.patch(f"{V1}/imports/{draft['id']}",
                                        json={"version": draft["version"], "rows": rows})).json()
            body = {"version": draft["version"]}
            found = await asyncio.gather(*(client.post(f"{V1}/imports/{draft['id']}/confirm", json=body)
                                           for _ in range(4)))
            assert {response.status_code for response in found} == {200}
            assert len({response.text for response in found}) == 1
    asyncio.run(test())
    assert saved(book) == 4


def test_stale_edits_lose(bank):
    [draft] = bank.upload(ofx(JANUARY), account=bank.bank)["items"]
    bank.fill(draft)
    body = {"version": draft["version"], "rows": [{"row": 0, "action": "skip"}]}
    assert bank("PATCH", f"/imports/{draft['id']}", body, 409)["error"]["code"] == "stale"
    assert bank.confirm(draft, 409)["error"]["code"] == "stale"


CSV = "When,What,Out,Balance\n05/01/2026,Cafe,4.50,95.50\n06/01/2026,Shop,5.50,90.00\nTotal,,x,\n"


def test_csv_mapping_is_remembered(bank):
    [draft] = bank.upload(CSV, "jan.csv", bank.bank)["items"]
    assert (draft["status"], draft["statement"]["needs"]) == ("options", ["date"])
    assert bank.confirm(draft, 409)["error"]["code"] == "conflict"
    mapping = {"skip": 1, "date": 0, "description": 1, "money_out": 2}
    path = f"/imports/{draft['id']}/options"
    draft = bank("PUT", path, {"version": draft["version"], "mapping": mapping})
    assert draft["statement"]["needs"] == ["date_format"]  # 5 January or 1 May?
    draft = bank("PUT", path, {"version": draft["version"], "date_format": "dmy"})
    assert [(r["date"], r["amount"], r["action"]) for r in draft["rows"]] == [
        ("2026-01-05", "-4.50", "add"), ("2026-01-06", "-5.50", "add"), (None, None, "skip")]
    body = {"version": draft["version"], "rows": [{"row": 2, "action": "add"}]}
    bank("PATCH", f"/imports/{draft['id']}", body, 422)
    bank.confirm(bank.fill(draft))
    assert bank.balance() == "-10.00"
    # Next month needs no questions, and yesterday's coffee is not today's.
    text = CSV.replace("05/01/2026", "07/01/2026").replace("06/01/2026", "08/02/2026")
    [following] = bank.upload(text, "feb.csv", bank.bank)["items"]
    assert (following["status"], actions(following)) == ("review", ["add", "add", "skip"])
    assert actions(bank.upload(CSV, "jan.csv", bank.bank)["items"][0]) == ["skip"] * 3
    # A different layout with as many columns is asked about again.
    moved = CSV.replace("When,What,Out,Balance", "When,What,Balance,Out")
    assert bank.upload(moved, "x.csv", bank.bank)["items"][0]["status"] == "options"


def test_qif(bank):
    data = b"!Type:Bank\nD1/25/2026\nT-12.00\nPLunch\nLFood\n^\nD1/26/2026\nT100.00\nPWork\nLPay\n^\n"
    [draft] = bank.upload(data, "x.qif", bank.bank)["items"]
    assert [r["account_id"] for r in draft["rows"]] == [bank.ids["Food"], bank.ids["Pay"]]
    bank.confirm(draft)
    assert (bank.balance(), bank.balance("Pay")) == ("88.00", "-100.00")


def test_bad_uploads(bank, book):
    for data in (b"", b"\x89PNG\0\0", ofx(JANUARY)[:700], b"OFXHEADER:100<!DOCTYPE x [<!ENTITY a 'b'>]><OFX></OFX>"):
        assert bank.upload(data, expect=422)["error"]["field"] == "file"
    assert bank.upload(ofx(JANUARY, currency="EUR"), account=bank.bank, expect=422)["error"]["field"] == "account_id"
    bank.upload(b"x" * (21 * 1024 * 1024), expect=413)
    assert bank("GET", "/imports")["items"] == []
    assert saved(book) == 0


def test_discard(bank):
    [draft] = bank.upload(ofx(JANUARY), account=bank.bank)["items"]
    bank("DELETE", f"/imports/{draft['id']}?version={draft['version']}")
    bank("GET", f"/imports/{draft['id']}", expect=404)
    assert bank.app.state.db.con.execute("SELECT count(*) FROM import_files").fetchone()[0] == 0


def test_viewers_can_only_look(bank):
    [draft] = bank.upload(ofx(JANUARY), account=bank.bank)["items"]
    bank("GET", f"/imports/{draft['id']}", role="viewer")
    bank("POST", f"/imports/{draft['id']}/confirm", {"version": draft["version"]}, 403, "viewer")
    bank.upload(ofx(JANUARY), expect=403, role="viewer")
    path = f"/accounts/{bank.bank}"
    body = {"statement_date": "2026-01-31", "ending_balance": "0.00"}
    bank("POST", f"{path}/reconcile", body, 403, "viewer")
    bank("GET", f"{path}/reconciliations", role="viewer")
    bank("POST", f"{path}/reconciliations/undo", {"statement_date": "2026-01-31", "version": "x", "confirm": True}, 403)
    for role in ("viewer", "editor"):
        bank("GET", "/book/export", expect=403, role=role)
        bank.upload(b"x", expect=403, role=role, path="/book/import")


# Reconciling

@pytest.fixture
def january(bank):
    bank.confirm(bank.fill(bank.upload(ofx(JANUARY), account=bank.bank)["items"][0]))
    bank.path = f"/accounts/{bank.bank}/reconcile"
    return bank


def test_reconcile_from_start_to_undo(january):
    call, path = january, january.path
    call("GET", path, expect=404)
    call("POST", path, {"statement_date": "2026-02-30", "ending_balance": "1.00"}, 422)
    call("POST", path, {"statement_date": "2026-01-31", "ending_balance": "1.005"}, 422)
    call("GET", path, expect=404)
    view = call("POST", path, {"statement_date": "2026-01-31", "ending_balance": "2429.15"}, 201)
    assert (view["difference"], [i["cleared"] for i in view["items"]]) == ("0.25", [True] * 4)  # imported, so cleared
    assert call("POST", f"{path}/finish", {"version": view["version"]}, 409)["error"]["code"] == "conflict"

    interest = {"request_id": "interest-01", "date": "2026-01-31", "amount": "0.25", "account_id": call.ids["Pay"],
                "description": "Interest"}
    view = call("POST", f"{path}/entry", interest, 201)
    assert (view["difference"], len(view["items"])) == ("0.00", 5)
    assert len(call("POST", f"{path}/entry", interest, 201)["items"]) == 5  # sent twice
    call("POST", f"{path}/entry", {**interest, "request_id": "interest-02", "date": "2026-02-01"}, 422)

    view = call("GET", path)  # left and came back
    result = call("POST", f"{path}/finish", {"version": view["version"]})
    assert (result["count"], result["ending_balance"]) == (5, "2429.15")
    call("GET", path, expect=404)
    past = call("GET", f"/accounts/{call.bank}/reconciliations")
    assert [(i["statement_date"], i["by"], i["ending_balance"]) for i in past["items"]] == [
        ("2026-01-31", PEOPLE["editor"], "2429.15")]
    assert call("GET", f"/accounts/{call.bank}")["reconciled_balance"] == "2429.15"

    body = {"statement_date": "2026-01-31", "version": past["version"]}
    refused = call("POST", f"/accounts/{call.bank}/reconciliations/undo", body, 409, "admin")["error"]
    assert refused["field"] == "confirm" and "2026-01-31" in refused["message"]
    call("POST", f"/accounts/{call.bank}/reconciliations/undo", {**body, "confirm": True}, role="admin")
    call("POST", f"/accounts/{call.bank}/reconciliations/undo", {**body, "confirm": True}, 409, "admin")
    assert call("GET", f"/accounts/{call.bank}")["reconciled_balance"] == "0.00"
    rows = call("GET", "/audit?op=reconcile", role="admin")["items"]
    assert [r["op"] for r in rows] == ["reconcile.undo", "reconcile.finish"]
    assert rows[0]["before"]["reconciled_balance"] == "2429.15"


def test_two_people_reconcile_one_account(january):
    call, path = january, january.path
    view = call("POST", path, {"statement_date": "2026-01-31", "ending_balance": "2424.40"}, 201)
    body = {"statement_date": "2026-01-31", "ending_balance": "5.00"}
    assert "Open that one" in call("POST", path, body, 409, "admin")["error"]["message"]
    a, b = [i["split_id"] for i in view["items"] if i["amount"] == "-4.50"]
    # Each works from a page loaded before the other's change. Both ticks count.
    call("POST", f"{path}/marks", {"split_ids": [a], "cleared": False})
    after = call("POST", f"{path}/marks", {"split_ids": [b], "cleared": False}, role="admin")
    assert [i["cleared"] for i in after["items"]].count(False) == 2
    assert call("POST", f"{path}/finish", {"version": view["version"]}, 409)["error"]["code"] == "stale"
    assert call("PATCH", path, {"version": view["version"], "ending_balance": "1.00"}, 409)["error"]["code"] == "stale"
    view = call("PATCH", path, {"version": after["version"], "ending_balance": "2437.90"})
    assert view["difference"] == "0.00"
    call("POST", f"{path}/finish", {"version": view["version"]}, role="admin")
    assert call("POST", f"{path}/finish", {"version": view["version"]}, 404)
    assert call("GET", f"/accounts/{call.bank}")["reconciled_balance"] == "2437.90"


def test_book_changes_under_a_draft(january):
    call, path = january, january.path
    view = call("POST", path, {"statement_date": "2026-01-31", "ending_balance": "2428.90"}, 201)
    first = view["items"][0]
    shown = call("GET", f"/transactions/{first['transaction_id']}")
    call("DELETE", f"/transactions/{shown['id']}?version={shown['version']}")
    assert call("GET", path)["difference"] == "-4.50"
    assert call("POST", f"{path}/finish", {"version": view["version"]}, 409)["error"]["code"] == "conflict"


def test_draft_is_discarded_and_listed(january):
    call, path = january, january.path
    view = call("POST", path, {"statement_date": "2026-01-31", "ending_balance": "1.00"}, 201)
    assert [i["account_id"] for i in call("GET", "/reconciliations/open")["items"]] == [call.bank]
    assert call("POST", f"{path}/suggest")["split_ids"] is None
    call("DELETE", f"{path}?version=old", expect=409)
    call("DELETE", f"{path}?version={view['version']}")
    assert call("GET", "/reconciliations/open")["items"] == []


def test_worker_killed_during_reconciling(january):
    call, path = january, january.path
    view = call("POST", path, {"statement_date": "2026-01-31", "ending_balance": "2428.90"}, 201)
    worker = call.app.state.worker
    old = worker.process.pid
    os.kill(old, signal.SIGKILL)
    wait_until(lambda: worker.process and worker.process.pid != old and not worker.lock.locked(), 30)
    assert call("GET", path) == view
    call("POST", f"{path}/finish", {"version": view["version"]})


# Whole books

def export(call):
    response = call.client.get(f"{V1}/book/export", headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert "attachment" in response.headers["content-disposition"]
    return response.content


def test_export_then_import_into_an_empty_book(january, real, cloudflare, tmp_path):
    call = january
    data = export(call)
    text = gzip.decompress(data)
    assert text.startswith(b"<?xml") and b"<gnc-v2" in text and text.count(b"<gnc:transaction ") == 4
    assert list(real.data.glob("export-*")) == []
    accounts = call("GET", "/accounts")
    found = call("GET", "/search?limit=500")
    refused = call.upload(data, expect=409, role="admin", path="/book/import")
    assert "empty" in refused["error"]["message"]
    assert call("GET", "/accounts") == accounts

    path = tmp_path / "second" / "book.gnucash"
    path.parent.mkdir()
    subprocess.run([sys.executable, "-c", CREATE, str(path)], check=True, cwd=REPO, capture_output=True)
    before = path.read_bytes()
    app = create_app(replace(real, book=path, data=tmp_path / "data2"), cloudflare)
    with TestClient(app, base_url=ORIGIN) as client:
        second = Api(client, app)
        result = second.upload(data, role="admin", path="/book/import")
        assert (result["accounts"], result["transactions"]) == (4, 4)
        assert second("GET", "/accounts", role="admin") == accounts
        assert second("GET", "/search?limit=500", role="admin") == found
        kept = tmp_path / "data2" / "replaced" / result["kept_as"]
        assert (kept / "uploaded.gnucash").read_bytes() == data
        assert sqlite3.connect(kept / "book.gnucash").execute("SELECT count(*) FROM accounts").fetchone()[0] <= 2
        assert len(before) > 0
        second("POST", "/accounts", {"name": "New", "type": "BANK"}, 201, "admin")  # open for writing
        assert [r["op"] for r in second("GET", "/audit?op=book", role="admin")["items"]] == ["book.import"]
    assert [p.name for p in path.parent.iterdir() if p.name.startswith(".import")] == []


def test_import_the_sample_book(api):
    plain = SAMPLE.read_bytes()
    plain = gzip.decompress(plain) if plain[:2] == b"\x1f\x8b" else plain
    result = api.upload(plain, role="admin", path="/book/import")
    assert (result["accounts"], result["transactions"]) == (64, 2)
    assert len(api("GET", "/accounts")["items"]) == result["accounts"]


def test_import_warns_about_postponed_dates(api, real, tmp_path):
    from web.tests.engine.test_postponed import make
    make(tmp_path / "x.xml")
    text = (tmp_path / "x.xml").read_bytes()
    text = gzip.decompress(text) if text[:2] == b"\x1f\x8b" else text
    put_off = (b"<sx:deferredInstance><sx:last><gdate>1970-01-01</gdate></sx:last><sx:rem-occur>0</sx:rem-occur>"
               b"<sx:instanceCount>1</sx:instanceCount></sx:deferredInstance>")
    data = text.replace(b"</sx:schedule>", b"</sx:schedule>" + put_off)
    error = api.upload(data, expect=409, role="admin", path="/book/import")["error"]
    assert error["field"] == "confirm_lost_dates" and "Rent on January 5, 2026." in error["message"]
    assert api("GET", "/accounts")["items"] == [] and not (real.data / "replaced").exists()
    assert api("GET", "/audit?op=book", role="admin")["items"] == []
    response = api.client.post(f"{V1}/book/import?confirm_lost_dates=true", content=data,
                               headers=headers("admin", **{"Content-Type": "application/octet-stream"}))
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["accounts"] == 2 and result["lost_dates"] == [{"name": "Rent", "date": "2026-01-05"}]


def test_whole_book_refusals(api, real):
    plain = SAMPLE.read_bytes()
    plain = gzip.decompress(plain) if plain[:2] == b"\x1f\x8b" else plain
    head, rest = plain[:plain.index(b"<gnc-v2")], plain[plain.index(b"<gnc-v2"):]
    entity = b'<!DOCTYPE gnc-v2 [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
    bad = [b"", b"hello", head + entity + rest, plain.replace(b"</gnc:book>", entity + b"</gnc:book>"),
           plain[:len(plain) // 2], gzip.compress(plain)[:500], plain.decode().encode("utf-16"),
           b'<?xml version="1.0"?>\n<html/>', bomb(head + rest[:200]),
           sqlite_bytes(real.book), plain.replace(b"trn:date-posted", b"trn:date-postex")]
    for data in bad:
        error = api.upload(data, expect=422, role="admin", path="/book/import")["error"]
        assert error["field"] == "file", error
    assert api("GET", "/accounts")["items"] == []
    assert not (real.data / "replaced").exists()
    api("POST", "/accounts", {"name": "Still works", "type": "BANK"}, 201)


def test_an_import_is_stopped_before_the_worker_when_memory_runs_out():
    program = """
from web.engine import convert
convert.run = lambda *_: {"score": open("/proc/self/oom_score_adj").read().strip()}
convert.main("import", "", "")
"""
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True)
    assert done.stdout == '{"score": "1000"}\n'


def bomb(start):
    """450 MB of blanks, packed small. Packed piece by piece: held whole, it took 900 MB."""
    packer = zlib.compressobj(wbits=31)
    blank = b" " * (1024 * 1024)
    return b"".join([packer.compress(start), *(packer.compress(blank) for _ in range(450)), packer.flush()])


def sqlite_bytes(path):
    copy = path.with_name("copy")
    shutil.copy(path, copy)
    return copy.read_bytes()
