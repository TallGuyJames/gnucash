"""Scheduled transactions, budgets, prices and investments through the API and the real engine."""

from datetime import date, timedelta

import pytest

from .conftest import headers
from .test_engine_e2e import accounts, call, real, saved  # noqa: F401 (fixtures)


def ops(call, prefix):
    return [row["op"] for row in call("GET", f"/audit?op={prefix}")["items"]]


def test_scheduled(call, accounts, book):
    bank, food = accounts
    first = date.today() - timedelta(days=7)
    made = call("POST", "/scheduled", {
        "request_id": "schedule-1", "name": "Lunch", "frequency": "weekly", "start_date": first.isoformat(),
        "splits": [{"account_id": food, "value": "12.50"}, {"account_id": bank, "value": "-12.50"}],
    }, expect=201)
    path = f"/scheduled/{made['id']}"
    assert call("GET", "/scheduled")["items"] == [made]
    due = call("GET", "/scheduled/due")["items"]
    assert [item["date"] for item in due] == [first.isoformat(), date.today().isoformat()]
    assert len(call("GET", "/scheduled/upcoming?days=14")["items"]) == 4

    items = [{"scheduled_id": made["id"], "date": item["date"], "action": action}
             for item, action in zip(due, ("post", "skip"))]
    body = {"request_id": "process-1", "items": items}
    done = call("POST", "/scheduled/process", body)
    assert (done["posted"], done["skipped"], saved(book)) == (1, 1, 1 + 1)  # The template is one too.
    assert call("POST", "/scheduled/process", body) == done  # The same click again.
    again = call("POST", "/scheduled/process", {"items": items}, expect=409)  # Somebody else's click.
    assert again["error"]["code"] == "conflict"
    assert call("GET", f"/accounts/{food}")["balance"] == "12.50"

    changed = call("PATCH", path, {"version": made["version"], "auto_create": True, "end_date": None,
                                   "splits": made["splits"]})
    assert changed["auto_create"] is True and changed["splits"] == made["splits"]
    call("PATCH", path, {"version": made["version"], "name": "X"}, expect=409)
    assert call("POST", "/scheduled/run-automatic")["posted"] == 0
    call("DELETE", f"{path}?version={changed['version']}")
    call("GET", path, expect=404)
    assert ops(call, "scheduled") == ["scheduled.delete", "scheduled.run_automatic", "scheduled.update",
                                      "scheduled.process", "scheduled.create"]


def test_budget(call, accounts):
    bank, food = accounts
    call("POST", "/transactions", {"date": "2025-02-28", "splits": [
        {"account_id": food, "value": "60.00"}, {"account_id": bank, "value": "-60.00"}]}, expect=201)
    made = call("POST", "/budgets", {"name": "2026", "start_date": "2026-01-01", "periods": 3}, expect=201)
    path = f"/budgets/{made['id']}"
    filled = call("POST", f"{path}/fill", {"version": made["version"]})
    assert filled["amounts"][0]["amounts"] == ["0.00", "60.00", "0.00"]
    amounts = [{"account_id": food, "period": 0, "amount": "10"}, {"account_id": food, "period": 2, "amount": None}]
    changed = call("PUT", f"{path}/amounts", {"version": filled["version"], "amounts": amounts})
    assert changed["amounts"][0]["amounts"] == ["10.00", "60.00", None]
    row, = call("GET", f"{path}/report")["items"]
    assert row["total"] == {"budget": "70.00", "actual": "0.00", "difference": "70.00"}
    copied = call("POST", f"{path}/copy", {"name": "Copy"}, expect=201)
    renamed = call("PATCH", f"/budgets/{copied['id']}", {"version": copied["version"], "name": "Other"})
    assert {item["name"] for item in call("GET", "/budgets")["items"]} == {"2026", "Other"}
    call("DELETE", f"/budgets/{copied['id']}?version={renamed['version']}")
    assert [item["name"] for item in call("GET", "/budgets")["items"]] == ["2026"]


def test_investments(call, accounts):
    bank, _ = accounts
    security = call("POST", "/securities", {"symbol": "A/B", "exchange": "NYSE", "name": "Acme"}, expect=201)
    assert call("GET", "/securities/NYSE::A/B") == security
    security = call("PATCH", "/securities/NYSE::A/B", {"version": security["version"], "name": "Acme Inc"})
    shares = call("POST", "/accounts", {"name": "Shares", "type": "STOCK", "currency": "NYSE::A/B"}, expect=201)["id"]
    gains = call("POST", "/accounts", {"name": "Gains", "type": "INCOME", "currency": "USD"}, expect=201)["id"]
    trade = {"account_id": shares, "cash_account_id": bank}
    call("POST", "/investments/buy", {**trade, "date": "2026-01-05", "shares": "10", "price": "10"}, expect=201)
    call("POST", "/investments/split", {"account_id": shares, "date": "2026-01-06", "new_shares": 2, "old_shares": 1},
         expect=201)
    call("POST", "/investments/dividend", {**trade, "date": "2026-01-07", "amount": "3",
                                           "income_account_id": gains}, expect=201)
    body = {**trade, "date": "2026-01-08", "shares": "5", "price": "8", "gain_account_id": gains,
            "request_id": "sell-0001"}
    sold = call("POST", "/investments/sell", body, expect=201)
    assert sold["realised_gain"] == "15.00"  # 5 x 8.00 less 5 x 5.00
    assert call("POST", "/investments/sell", body, expect=201) == sold
    assert call("GET", "/investments/gains?date_from=2026-01-08")["items"][0]["gain"] == "15.00"
    held, = call("GET", "/investments/holdings")["items"]
    assert (held["quantity"], held["cost"], held["value"]) == ("15.0000", "75.00", "120.00")
    assert call("POST", "/investments/work-out-gains", {"account_id": shares, "gain_account_id": gains})["items"]
    price = call("POST", "/prices", {"commodity": "NYSE::A/B", "currency": "USD", "date": "2026-02-01",
                                     "price": "9.125"}, expect=201)
    assert call("GET", "/prices/latest?commodity=NYSE::A/B&currency=USD")["price"] == price
    assert len(call("GET", "/prices?commodity=NYSE::A/B")["items"]) == 3
    call("DELETE", f"/prices/{price['id']}?version={price['version']}")
    assert len(call("GET", "/prices")["items"]) == 2


@pytest.mark.parametrize("method, path", [
    ("POST", "/scheduled"), ("POST", "/scheduled/process"), ("POST", "/scheduled/run-automatic"),
    ("PATCH", "/scheduled/{id}"), ("DELETE", "/scheduled/{id}?version=x"), ("POST", "/budgets"),
    ("PATCH", "/budgets/{id}"), ("PUT", "/budgets/{id}/amounts"), ("POST", "/budgets/{id}/fill"),
    ("POST", "/budgets/{id}/copy"), ("DELETE", "/budgets/{id}?version=x"), ("POST", "/securities"),
    ("PATCH", "/securities/A::B"), ("POST", "/prices"), ("DELETE", "/prices/{id}?version=x"),
    ("POST", "/investments/buy"), ("POST", "/investments/sell"), ("POST", "/investments/dividend"),
    ("POST", "/investments/split"), ("POST", "/investments/work-out-gains")])
def test_viewers_cannot_change_anything(client, method, path):
    reply = client.request(method, "/api/v1" + path.format(id="0" * 32), json={}, headers=headers("viewer"))
    assert (reply.status_code, reply.json()["error"]["code"]) == (403, "forbidden")
