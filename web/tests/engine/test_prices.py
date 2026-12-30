import sqlite3

import pytest

from web.engine.book import Book
from web.engine.errors import OpError

from .conftest import Direct


def refused(call, op, code, field=None, **args):
    with pytest.raises(OpError) as error:
        call(op, **args)
    assert (error.value.code, error.value.field) == (code, field), error.value


def acme(call, **extra):
    return call("securities.create", **{"symbol": "ACME", "exchange": "NASDAQ",
                                        "name": "Acme Inc"} | extra)


def test_currencies(call):
    items = {i["code"]: i for i in call("currencies.list")["items"]}
    assert items["USD"] == {"code": "USD", "name": "US Dollar", "places": 2, "in_use": True}
    assert (items["JPY"]["places"], items["JPY"]["in_use"]) == (0, False)
    assert len(items) > 150


def test_securities(call):
    made = acme(call, request_id="form-1")
    assert (made["id"], made["places"], made["latest_price"]) == ("NASDAQ::ACME", 4, None)
    assert acme(call, request_id="form-1") == made
    refused(call, "securities.create", "conflict", "symbol", symbol="ACME",
            exchange="NASDAQ", name="Other")
    for bad, field in (({"exchange": "CURRENCY"}, "exchange"), ({"symbol": ""}, "symbol"),
                       ({"symbol": "A::B"}, "symbol"), ({"places": 10}, "places"),
                       ({"exchange": "template"}, "exchange")):
        with pytest.raises(OpError) as error:
            acme(call, **bad)
        assert error.value.field == field
    changed = call("securities.update", id=made["id"], version=made["version"],
                   name="Acme Holdings", code="US0000000001")
    assert (changed["name"], changed["code"]) == ("Acme Holdings", "US0000000001")
    refused(call, "securities.update", "stale", "version", id=made["id"],
            version=made["version"], name="X")
    refused(call, "securities.get", "not_found", id="USD")
    refused(call, "securities.get", "not_found", id="template::template")
    assert changed in call("securities.list")["items"]


def test_prices(call):
    acme(call)
    given = {"commodity": "NASDAQ::ACME", "currency": "USD"}
    first = call("prices.add", **given, date="2026-03-08", price="12.3456", request_id="p")
    assert call("prices.add", **given, date="2026-03-08", price="12.3456",
                request_id="p") == first
    assert (first["price"], first["date"], first["source"]) == ("12.3456", "2026-03-08",
                                                                "user:price-editor")
    second = call("prices.add", **given, date="2026-11-01", price="15")
    assert second["price"] == "15.00"
    assert call("prices.latest", **given)["price"] == second
    assert call("prices.list", **given)["items"] == [second, first]
    # Another price for the same day replaces the first.
    third = call("prices.add", **given, date="2026-11-01", price="16")
    assert call("prices.list", **given)["items"] == [third, first]
    page = call("prices.list", **given, limit=1)
    assert page["items"] == [third] and page["next_cursor"]
    rest = call("prices.list", **given, limit=1, cursor=page["next_cursor"])
    assert rest == {"items": [first], "next_cursor": None}
    refused(call, "prices.delete", "stale", "version", id=third["id"], version="x")
    call("prices.delete", id=third["id"], version=third["version"])
    refused(call, "prices.get", "not_found", id=third["id"])
    assert call("securities.get", id="NASDAQ::ACME")["latest_price"] == first


def test_exchange_rate(call):
    rate = call("prices.add", commodity="EUR", currency="USD", date="2026-03-08",
                price="1.0825")
    assert call("prices.latest", commodity="EUR", currency="USD")["price"] == rate
    assert call("prices.latest", commodity="EUR", currency="JPY")["price"] is None


def test_bad_prices(call):
    good = {"commodity": "EUR", "currency": "USD", "date": "2026-03-08", "price": "1"}
    for bad, field in (({"price": "0"}, "price"), ({"price": "-1"}, "price"),
                       ({"price": 1.5}, "price"), ({"date": "2026-02-29"}, "date"),
                       ({"currency": "EUR"}, "currency"), ({"currency": "XYZ"}, "currency"),
                       ({"commodity": "NYSE::NONE"}, "commodity")):
        refused(call, "prices.add", "invalid", field, **good | bad)


def test_reopen(sample):
    with Book.open(sample) as book:
        call = Direct(book)
        acme(call, request_id="form-1")
        gone = call("prices.add", commodity="NASDAQ::ACME", currency="USD",
                    date="2026-03-08", price="1")
        call("prices.add", commodity="NASDAQ::ACME", currency="USD", date="2026-03-08",
             price="2.5")
        call("prices.add", commodity="NASDAQ::ACME", currency="USD", date="2028-02-29",
             price="0.3333", request_id="form-2")
        before = [call(op) for op in ("securities.list", "prices.list")]
    with Book.open(sample) as book:
        call = Direct(book)
        assert [call(op) for op in ("securities.list", "prices.list")] == before
        acme(call, request_id="form-1")
    with sqlite3.connect(sample) as db:
        assert not db.execute("SELECT 1 FROM prices WHERE guid = ?", (gone["id"],)).fetchall()
