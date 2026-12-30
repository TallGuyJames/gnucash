import asyncio
import csv
import io

import pytest

from web.api.errors import ApiError
from web.api.routes import export

from .conftest import ORIGIN, headers
from .test_worker import running
from .test_engine_e2e import accounts, call, lunch, real  # noqa: F401  (fixtures)

V1 = "/api/v1"


def table(call, path):  # noqa: F811
    """Through the app of the `call` fixture, as a viewer would download it."""
    response = call.client.get(V1 + path, headers=headers())
    assert response.status_code == 200, response.text
    assert response.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert response.headers["Content-Disposition"].startswith("attachment;")
    assert response.content.startswith(b"\xef\xbb\xbf")
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))


@pytest.mark.parametrize(
    "text",
    ["=1+1", "+1+1", "-1+1", "@SUM(A1)", "\t=1", "\r=1", " =1", "\n=1", "-", "--5", "-5 off", "\uff1d1", "-1/3"],
)
def test_formulas_become_text(text):
    assert export.safe(text) == "'" + text


@pytest.mark.parametrize("text", ["", "Lunch", "-60.00", "60", "a=b", "2026-01-31", "1/3"])
def test_other_cells_are_untouched(text):
    assert export.safe(text) == text


def test_register(call, accounts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(export, "PAGE", 2)
    bank, _ = accounts
    for day in range(1, 6):
        body = lunch(accounts, f"{day}.10", date=f"2026-01-0{day}", description='=HYPERLINK("x")', notes="Caf\u00e9, \"two\"\nlines")
        body["splits"][1]["memo"] = "@memo"
        call("POST", "/transactions", body, expect=201)
    rows = table(call, f"/accounts/{bank}/register.csv")
    assert [row["Balance"] for row in rows] == ["-15.50", "-10.40", "-6.30", "-3.20", "-1.10"]
    assert rows[0] == {
        "Date": "2026-01-05", "Number": "", "Description": "'=HYPERLINK(\"x\")", "Transfer": "Food",
        "Memo": "'@memo", "Notes": "Caf\u00e9, \"two\"\nlines", "Reconciled": "n", "Amount": "-5.10",
        "Balance": "-15.50",
    }  # fmt: skip
    rows = table(call, f"/accounts/{bank}/register.csv?order=asc&date_from=2026-01-02&date_to=2026-01-03")
    assert [row["Date"] for row in rows] == ["2026-01-02", "2026-01-03"]


def test_search(call, accounts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(export, "PAGE", 2)
    for n in range(5):
        call("POST", "/transactions", lunch(accounts, description=f"Meal {n}"), expect=201)
    call("POST", "/transactions", lunch(accounts, description="Other"), expect=201)
    rows = table(call, "/search.csv?text=meal")
    assert len(rows) == 10
    assert {row["Description"] for row in rows} == {f"Meal {n}" for n in range(5)}
    assert {(row["Account"], row["Value"], row["Currency"]) for row in rows} == {
        ("Food", "60.00", "USD"),
        ("Checking", "-60.00", "USD"),
    }


def test_nothing_found_is_only_a_header(call, accounts):  # noqa: F811
    assert table(call, "/search.csv?text=nothing") == []


def test_errors_are_not_files(client):
    for path in ("/search.csv?date_from=x", "/accounts/x/register.csv"):
        response = client.get(V1 + path, headers=headers("viewer"))
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid"
    assert client.get(f"{V1}/search.csv", headers={"Origin": ORIGIN}).status_code == 401


def test_too_many_rows(client, monkeypatch):
    monkeypatch.setattr(export, "MAX_ROWS", 1)
    for name in ("A", "B"):  # The fake worker lists its accounts for every search.
        client.post(f"{V1}/accounts", json={"name": name, "type": "BANK"}, headers=headers())
    response = client.get(f"{V1}/search.csv", headers=headers())
    assert response.status_code == 422
    assert "more than 1 rows" in response.json()["error"]["message"]


@pytest.mark.parametrize("changes, tries", [(0, 1), (1, 2), (9, 3)])
@pytest.mark.parametrize("sign", ["written", "stale"])
def test_starts_again_when_the_book_changes(client, app, changes, tries, sign):
    """A write between two pages, seen as a new audit row or as a lost cursor."""
    db, seen = app.state.db, []

    async def read(op, limit, cursor):
        if cursor is None:
            seen.append(op)
            return {"items": [len(seen)], "next_cursor": "next"}
        if len(seen) <= changes:
            if sign == "stale":
                raise ApiError("stale", "The list changed.")
            db.begin_write("a", "x.y", None, None, None, "", None)
        return {"items": [len(seen)], "next_cursor": None}

    if changes >= tries:
        with pytest.raises(ApiError, match="being changed"):
            asyncio.run(export.everything(read, db, "x"))
    else:
        assert asyncio.run(export.everything(read, db, "x")) == [tries, tries]
    assert len(seen) == tries


def test_downloads_take_turns(settings, cloudflare, monkeypatch):
    """Several large ones side by side once kept everybody else out of the engine."""
    now, most = 0, 0

    async def everything(*_, **__):
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.1)
        now -= 1
        return []

    monkeypatch.setattr(export, "everything", everything)

    async def test():
        async with running(settings, cloudflare) as client:
            paths = [f"{V1}/search.csv", f"{V1}/accounts/{'1' * 32}/register.csv"] * 4
            found = await asyncio.gather(*(client.get(path) for path in paths))
            assert sorted(response.status_code for response in found) == [200] * 5 + [503] * 3
            assert (await client.get(paths[0])).status_code == 200

    asyncio.run(test())
    assert most == 1
