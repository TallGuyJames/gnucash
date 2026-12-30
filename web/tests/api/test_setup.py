import pytest

from .conftest import headers
from .test_engine_e2e import call, real, saved  # noqa: F401  (fixtures)

V1 = "/api/v1"


@pytest.fixture
def chart(call):  # noqa: F811
    charts = call("GET", "/setup/charts")["items"]
    assert all(item["id"] and item["title"] and item["accounts"] for item in charts)
    return charts[0]["id"]


def usable(accounts, kind):
    return [a["id"] for a in accounts if a["type"] == kind and not a["placeholder"]]


def test_first_run(call, chart, book):  # noqa: F811
    assert call("GET", "/book")["account_count"] == 0
    body = {"chart": chart, "currency": "USD", "request_id": "setup-0001"}
    made = call("POST", "/setup/chart", body, expect=201)
    assert call("GET", "/accounts")["items"] == made["items"]
    assert call("POST", "/setup/chart", body, expect=201) == made  # A second click.
    again = call("POST", "/setup/chart", {"chart": chart}, expect=409)
    assert again["error"]["code"] == "conflict"

    bank = usable(made["items"], "BANK")[0]
    body = {"date": "2026-01-01", "balances": [{"account_id": bank, "amount": "1500.25"}], "request_id": "setup-0002"}
    opened = call("POST", "/setup/opening_balances", body, expect=201)
    assert len(opened["items"]) == 1
    assert call("POST", "/setup/opening_balances", body, expect=201) == opened
    assert call("GET", f"/accounts/{bank}")["balance"] == "1500.25"
    assert saved(book) == 1

    rows = call("GET", "/audit?op=setup")["items"]
    assert [(r["op"], r["object_id"], r["before"], r["after"], r["outcome"]) for r in rows] == [
        ("setup.opening_balances", "book", None, opened, "ok"),
        ("setup.apply_chart", "book", None, made, "ok"),
    ]


def test_retry_after_a_lost_answer(call, chart, book):  # noqa: F811
    """The API's own record of the results is wiped, as if both answers had been lost."""
    body = {"chart": chart, "request_id": "setup-0001"}
    made = call("POST", "/setup/chart", body, expect=201)["items"]
    bank = usable(made, "BANK")[0]
    balances = {"date": "2026-01-01", "balances": [{"account_id": bank, "amount": "5"}], "request_id": "setup-0002"}
    opened = call("POST", "/setup/opening_balances", balances, expect=201)
    call.app.state.db.con.execute("UPDATE idempotency SET result = NULL")
    call("POST", "/setup/chart", body, expect=409)  # The accounts are there, so it is refused.
    assert call("GET", "/accounts")["items"][0]["id"] == made[0]["id"]
    assert call("POST", "/setup/opening_balances", balances, expect=201) == opened
    assert saved(book) == 1


def test_one_bad_balance_saves_nothing(call, chart, book):  # noqa: F811
    accounts = call("POST", "/setup/chart", {"chart": chart}, expect=201)["items"]
    bank, expense = usable(accounts, "BANK")[0], usable(accounts, "EXPENSE")[0]

    def refuse(second, field):
        body = {"date": "2026-01-01", "balances": [{"account_id": bank, "amount": "5"}, second]}
        assert call("POST", "/setup/opening_balances", body, expect=422)["error"]["field"] == field

    refuse({"account_id": expense, "amount": 5}, "balances.1.amount")
    refuse({"account_id": expense, "amount": "5.001"}, "balances.1.amount")
    refuse({"account_id": bank, "amount": "5"}, "balances.1.account_id")
    assert saved(book) == 0
    assert len(call("GET", "/audit?op=setup")["items"]) == 1


def test_company_settings(call):  # noqa: F811
    before = call("GET", "/settings")
    assert before["fiscal_year_start"] == "01-01"
    change = {"version": before["version"], "company": {"name": "Example Company", "address": "1 Main St\nTown"}}
    after = call("PATCH", "/settings", change)
    assert after["company"] == {**before["company"], **change["company"]}
    later = call("PATCH", "/settings", {"version": after["version"], "fiscal_year_start": "07-01"})
    assert (later["company"], later["fiscal_year_start"]) == (after["company"], "07-01")
    assert call("GET", "/settings") == later

    assert call("PATCH", "/settings", change, expect=409)["error"]["code"] == "stale"
    version = later["version"]
    for bad, field in (
        ({"fiscal_year_start": "02-29"}, "fiscal_year_start"),
        ({"fiscal_year_start": "7"}, "fiscal_year_start"),
        ({"company": {"owner": "x"}}, "company.owner"),
        ({"company": {"name": None}}, "company.name"),
    ):
        error = call("PATCH", "/settings", {"version": version, **bad}, expect=422)["error"]
        assert error["field"] == field

    rows = call("GET", "/audit?object_id=book")["items"]
    assert [(r["op"], r["before"], r["after"]) for r in rows] == [
        ("book.update_settings", after, later),
        ("book.update_settings", before, after),
    ]


def test_closing_a_year(call, chart):  # noqa: F811
    accounts = call("POST", "/setup/chart", {"chart": chart}, expect=201)["items"]
    bank, expense = usable(accounts, "BANK")[0], usable(accounts, "EXPENSE")[0]

    def enter(date, expect):
        splits = [{"account_id": bank, "value": "-5"}, {"account_id": expense, "value": "5"}]
        return call("POST", "/transactions", {"date": date, "splits": splits}, expect=expect)

    before = call("GET", "/settings")
    assert before["closed_through"] is None
    closed = call("PATCH", "/settings", {"version": before["version"], "closed_through": "2025-12-31"})
    assert closed["closed_through"] == call("GET", "/settings")["closed_through"] == "2025-12-31"
    error = enter("2025-12-31", 409)["error"]
    assert (error["code"], error["field"]) == ("conflict", "date")
    enter("2026-01-01", 201)
    bad = {"version": closed["version"], "closed_through": "2999-01-01"}
    assert call("PATCH", "/settings", bad, expect=422)["error"]["field"] == "closed_through"
    # Leaving it out keeps it, and null opens the year again.
    kept = call("PATCH", "/settings", {"version": closed["version"], "company": {"name": "Example"}})
    assert kept["closed_through"] == "2025-12-31"
    opened = call("PATCH", "/settings", {"version": kept["version"], "closed_through": None})
    assert opened["closed_through"] is None
    enter("2025-12-31", 201)
    rows = call("GET", "/audit?object_id=book&op=book.update_settings")["items"]
    assert [(r["before"]["closed_through"], r["after"]["closed_through"]) for r in rows] == [
        ("2025-12-31", None),
        ("2025-12-31", "2025-12-31"),
        (None, "2025-12-31"),
    ]


def test_who_may_do_what(client):
    for role in ("viewer", "editor"):
        assert client.get(f"{V1}/settings", headers=headers(role)).status_code == 200
        for method, path in (
            ("GET", "/setup/charts"),
            ("POST", "/setup/chart"),
            ("POST", "/setup/opening_balances"),
            ("PATCH", "/settings"),
        ):
            assert client.request(method, V1 + path, json={}, headers=headers(role)).status_code == 403
