import sqlite3

import pytest

from web.api.db import Database
from web.api.settings import SettingsError

from .conftest import ACCOUNT, ADMIN, PEOPLE, headers, transaction

V1 = "/api/v1"


@pytest.fixture
def call(client):
    def call(method, path, body=None, *, role="editor", expect=200):
        response = client.request(method, V1 + path, json=body, headers=headers(role))
        assert response.status_code == expect, response.text
        return response.json()

    return call


@pytest.fixture
def audit(call):
    return lambda query="": call("GET", f"/audit{query}", role="admin")["items"]


def test_account_life(call, audit):
    made = call("POST", "/accounts", ACCOUNT, expect=201)
    path = f"/accounts/{made['id']}"
    assert call("GET", "/accounts", role="viewer")["items"] == [made]
    assert call("GET", path, role="viewer") == made
    changed = call("PATCH", path, {"version": made["version"], "name": "Savings"})
    assert (changed["name"], changed["currency"]) == ("Savings", "USD")
    assert call("PATCH", path, {"version": made["version"], "name": "X"}, expect=409)["error"]["code"] == "stale"
    assert call("DELETE", f"{path}?version={made['version']}", expect=409)["error"]["code"] == "stale"
    call("DELETE", path, expect=422)
    assert call("DELETE", f"{path}?version={changed['version']}") == {"id": made["id"], "deleted": True}
    call("GET", path, expect=404)

    rows = audit("?op=accounts")
    assert [(r["op"], r["before"], r["after"]) for r in rows] == [
        ("accounts.delete", changed, None),
        ("accounts.update", made, changed),
        ("accounts.create", None, made),
    ]
    assert {(r["email"], r["object_id"], r["outcome"]) for r in rows} == {(PEOPLE["editor"], made["id"], "ok")}


def test_account_update_sends_only_what_changed(call):
    """Null means no parent. For other fields it is a mistake."""
    made = call("POST", "/accounts", {**ACCOUNT, "parent_id": "3" * 32}, expect=201)
    path = f"/accounts/{made['id']}"
    call("PATCH", path, {"version": made["version"], "hidden": None}, expect=422)
    call("PATCH", path, {"name": "No version"}, expect=422)
    changed = call("PATCH", path, {"version": made["version"], "parent_id": None})
    assert changed == {**made, "parent_id": None, "version": changed["version"]}


def test_transaction_life(call, audit):
    made = call("POST", "/transactions", transaction(), expect=201)
    path = f"/transactions/{made['id']}"
    assert made["splits"][0]["value"] == "60.00"
    changed = call("PATCH", path, {"description": "Dinner", "splits": made["splits"], "version": made["version"]})
    assert changed["description"] == "Dinner"
    call("PATCH", path, {"num": "9", "version": made["version"]}, expect=409)
    call("PATCH", path, {"currency": "EUR", "version": changed["version"]}, expect=422)
    call("POST", f"{path}/void", {"version": changed["version"], "reason": ""}, expect=422)
    void = call("POST", f"{path}/void", {"version": changed["version"], "reason": "Entered twice"})
    assert (void["void"], void["void_reason"]) == (True, "Entered twice")
    back = call("POST", f"{path}/unvoid", {"version": void["version"]})
    call("DELETE", f"{path}?version={back['version']}")
    call("GET", path, role="viewer", expect=404)
    rows = audit("?op=transactions")
    assert [r["op"].split(".")[1] for r in rows] == ["delete", "unvoid", "void", "update", "create"]
    for later, earlier in zip(rows, rows[1:]):
        assert later["before"] == earlier["after"]


def test_reads_and_refusals_leave_no_audit_row(call, audit):
    before = audit()
    call("GET", "/accounts")
    call("GET", "/me")
    call("POST", "/transactions", transaction("refuse"), expect=422)
    call("DELETE", f"/transactions/{'0' * 32}?version=x", expect=404)
    call("POST", "/transactions", transaction(), role="viewer", expect=403)
    assert audit() == before


def test_engine_error_keeps_its_field(call):
    error = call("POST", "/transactions", transaction("refuse"), expect=422)["error"]
    assert error == {"code": "invalid", "message": "The splits do not add up to zero.", "field": "splits"}


def test_register_and_search_pass_filters(call):
    id = "1" * 32
    found = call("GET", f"/accounts/{id}/register?date_from=2026-01-01&limit=5&cursor=abc", role="viewer")
    assert found["args"] == {
        "account_id": id,
        "date_from": "2026-01-01",
        "date_to": None,
        "limit": 5,
        "cursor": "abc",
        "order": "desc",
    }
    found = call("GET", "/search?text=a%25b&amount_min=-5.10", role="viewer")
    assert (found["args"]["text"], found["args"]["amount_min"], found["args"]["limit"]) == ("a%b", "-5.10", 50)
    for bad in ("limit=0", "limit=501", "limit=x", "date_from=2026-13-01", "amount_min=1e5", "account_id=x"):
        call("GET", f"/search?{bad}", expect=422)


# People


def test_manage_people(call, audit):
    new = call("POST", "/users", {"email": " New@Example.com ", "role": "viewer"}, role="admin", expect=201)
    assert (new["email"], new["role"], new["created_by"]) == ("new@example.com", "viewer", ADMIN)
    call("POST", "/users", {"email": "new@example.com", "role": "admin"}, role="admin", expect=409)
    call("POST", "/users", {"email": "a\x1b[31m@example.com", "role": "viewer"}, role="admin", expect=422)
    call("POST", "/users", {"email": "nope", "role": "viewer"}, role="admin", expect=422)
    call("POST", "/users", {"email": "x@example.com", "role": "owner"}, role="admin", expect=422)
    assert call("PATCH", "/users/NEW@example.com", {"role": "editor"}, role="admin")["role"] == "editor"
    assert len(call("GET", "/users", role="admin")["items"]) == 4
    call("DELETE", "/users/new@example.com", role="admin")
    call("DELETE", "/users/new@example.com", role="admin", expect=404)
    call("PATCH", "/users/new@example.com", {"role": "admin"}, role="admin", expect=404)
    rows = audit("?object_id=new@example.com")
    assert [r["op"] for r in rows] == ["users.delete", "users.update", "users.create"]
    assert rows[1]["before"]["role"] == "viewer" and rows[1]["after"]["role"] == "editor"


def test_last_admin_stays(call, audit):
    before = audit()
    for role in ("viewer", "editor"):
        error = call("PATCH", f"/users/{ADMIN}", {"role": role}, role="admin", expect=409)["error"]
        assert error["code"] == "conflict"
    call("DELETE", f"/users/{ADMIN}", role="admin", expect=409)
    assert call("GET", "/me", role="admin")["role"] == "admin"
    assert audit() == before
    call("PATCH", f"/users/{PEOPLE['editor']}", {"role": "admin"}, role="admin")
    call("DELETE", f"/users/{ADMIN}", role="admin")


def test_audit_filters_and_paging(call, audit):
    for n in range(5):
        call("POST", "/transactions", transaction(f"n{n}"), expect=201)
    first = call("GET", "/audit?op=transactions&limit=2", role="admin")
    second = call("GET", f"/audit?op=transactions&limit=2&cursor={first['next_cursor']}", role="admin")
    third = call("GET", f"/audit?op=transactions&limit=2&cursor={second['next_cursor']}", role="admin")
    rows = first["items"] + second["items"] + third["items"]
    assert [r["after"]["description"] for r in rows] == ["n4", "n3", "n2", "n1", "n0"]
    assert third["next_cursor"] is None
    assert len(audit(f"?email={PEOPLE['editor']}")) == 5
    assert audit("?op=trans") == []
    today = rows[0]["at"][:10]
    assert len(audit(f"?date_from={today}&date_to={today}")) == 8
    assert audit("?date_to=2020-01-01") == [] and audit("?date_from=2999-01-01") == []
    call("GET", "/audit?cursor=x", role="admin", expect=422)


# app.db


def test_first_admin_is_seeded_once(tmp_path):
    db = Database(tmp_path / "app.db")
    with pytest.raises(SettingsError, match="GNCWEB_ADMIN_EMAIL"):
        db.seed_admin("")
    db.seed_admin("a@example.com")
    db.seed_admin("b@example.com")
    assert [user["email"] for user in db.users()] == ["a@example.com"]


def test_migrations(tmp_path):
    folder, path = tmp_path / "m", tmp_path / "app.db"
    folder.mkdir()
    (folder / "0001_a.sql").write_text("CREATE TABLE a (x);")
    (folder / "0003_c.sql").write_text("CREATE TABLE c (x);")
    # The table the constructor tidies.
    (folder / "0000_core.sql").write_text("CREATE TABLE idempotency (created_at);")
    Database(path, folder).close()
    (folder / "0002_b.sql").write_text("CREATE TABLE b (x);")  # Arrives later from another branch.
    Database(path, folder).close()
    (folder / "0004_bad.sql").write_text("CREATE TABLE d (x); CREATE TABLE a (x);")
    with pytest.raises(sqlite3.Error):
        Database(path, folder)
    names = {row[0] for row in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"a", "b", "c"} <= names and "d" not in names  # The failed one left nothing behind.
    (folder / "0004_bad.sql").unlink()
    (folder / "0003_c.sql").unlink()
    with pytest.raises(SettingsError, match="newer version"):
        Database(path, folder)


def test_failed_commit_does_not_block_later_ones(tmp_path):
    db = Database(tmp_path / "app.db")
    db.seed_admin("a@example.com")

    def no_commit(action, name, *_):
        denied = action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT"
        return sqlite3.SQLITE_DENY if denied else sqlite3.SQLITE_OK

    db.con.set_authorizer(no_commit)
    with pytest.raises(sqlite3.DatabaseError):
        db.add_user("a@example.com", "b@example.com", "viewer")
    db.con.set_authorizer(None)
    assert db.user("b@example.com") is None
    db.add_user("a@example.com", "c@example.com", "viewer")


def test_full_disk_is_reported_as_such(tmp_path):
    db = Database(tmp_path / "app.db")
    db.seed_admin("a@example.com")
    pages = db.con.execute("PRAGMA page_count").fetchone()[0]
    db.con.execute(f"PRAGMA max_page_count = {pages}")
    with pytest.raises(sqlite3.OperationalError, match="full"):
        for _ in range(50):
            db.begin_write("a@example.com", "x.create", None, {"text": "x" * 3000}, None, "", None)
    assert not db.con.in_transaction
