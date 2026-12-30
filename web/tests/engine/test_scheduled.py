import datetime
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from web.engine.book import Book
from web.engine.errors import OpError

from .conftest import Direct, ids

CHECKING = "Assets:Current Assets:Checking Account"


@pytest.fixture
def accounts(call):
    return ids(call)


def rent(accounts, **extra):
    return {"name": "Rent", "frequency": "monthly", "start_date": "2026-01-31", "splits": [
        {"account_id": accounts["Expenses:Books"], "value": "750.25", "memo": "Office"},
        {"account_id": accounts["Expenses:Cable"], "value": "49.75"},
        {"account_id": accounts[CHECKING], "value": "-800.00"}]} | extra


def dates(call, today, days=366, id=None):
    return [i["date"] for i in call("scheduled.upcoming", today=today, days=days)["items"]
            if id in (None, i["scheduled_id"])]


def pick(found, action="post"):
    return [{"scheduled_id": i["scheduled_id"], "date": i["date"], "action": action}
            for i in found]


def count(call):
    return len(call("transactions.list", limit=1000)["items"])


def refused(call, op, code, field=None, **args):
    with pytest.raises(OpError) as error:
        call(op, **args)
    assert (error.value.code, error.value.field or field) == (code, field), error.value
    return error.value.message


@pytest.mark.parametrize("schedule, expected", [
    ({"frequency": "once", "start_date": "2028-02-29"}, ["2028-02-29"]),
    ({"frequency": "daily", "interval": 2, "start_date": "2028-02-27"},
     ["2028-02-27", "2028-02-29", "2028-03-02"]),
    # Across both daylight-saving changes in Chicago (8 March and 1 November 2026).
    ({"frequency": "daily", "start_date": "2026-03-07"},
     ["2026-03-07", "2026-03-08", "2026-03-09"]),
    ({"frequency": "daily", "start_date": "2026-10-31"},
     ["2026-10-31", "2026-11-01", "2026-11-02"]),
    ({"frequency": "weekly", "start_date": "2026-03-01"},
     ["2026-03-01", "2026-03-08", "2026-03-15"]),
    ({"frequency": "weekly", "interval": 2, "start_date": "2026-12-25"},
     ["2026-12-25", "2027-01-08", "2027-01-22"]),
    ({"frequency": "twice_monthly", "days": [15, 1], "start_date": "2026-01-10"},
     ["2026-01-15", "2026-02-01", "2026-02-15", "2026-03-01"]),
    ({"frequency": "twice_monthly", "days": [15, 31], "start_date": "2028-01-20"},
     ["2028-01-31", "2028-02-15", "2028-02-29", "2028-03-15", "2028-03-31"]),
    ({"frequency": "twice_monthly", "days": [28, 31], "start_date": "2027-01-28"},
     ["2027-01-28", "2027-01-31", "2027-02-28", "2027-03-28", "2027-03-31"]),
    ({"frequency": "monthly", "start_date": "2026-01-31"},
     ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"]),
    ({"frequency": "monthly", "start_date": "2028-01-30"},
     ["2028-01-30", "2028-02-29", "2028-03-30", "2028-04-30"]),
    ({"frequency": "end_of_month", "start_date": "2028-01-10"},
     ["2028-01-31", "2028-02-29", "2028-03-31", "2028-04-30"]),
    ({"frequency": "quarterly", "start_date": "2026-08-31"},
     ["2026-08-31", "2026-11-30", "2027-02-28", "2027-05-31"]),
    ({"frequency": "monthly", "start_date": "2026-01-31", "weekend": "before"},
     ["2026-01-30", "2026-02-27", "2026-03-31"]),
    ({"frequency": "end_of_month", "start_date": "2026-05-31", "weekend": "before"},
     ["2026-05-29", "2026-06-30", "2026-07-31", "2026-08-31"]),
    ({"frequency": "yearly", "start_date": "2026-08-01", "weekend": "before"},
     ["2026-07-31"]),
    ({"frequency": "monthly", "start_date": "2026-02-01", "weekend": "after"},
     ["2026-02-02", "2026-03-02", "2026-04-01"]),
])
def test_dates_match_the_calendar(call, accounts, schedule, expected):
    start = datetime.date.fromisoformat(schedule["start_date"])
    made = call("scheduled.create", **rent(accounts, **schedule))
    found = dates(call, (start - datetime.timedelta(days=1)).isoformat())
    shown = call("scheduled.preview", dates=len(expected), **schedule)
    assert (shown["dates"], shown["schedule_text"]) == (expected, made["schedule_text"])
    assert found[:len(expected)] == expected
    assert schedule["frequency"] != "once" or found == expected
    for key in schedule:
        if key != "days":
            assert made[key] == schedule[key]
    assert made["days"] == (sorted(schedule["days"]) if "days" in schedule else None)


@pytest.mark.parametrize("schedule, expected", [
    # Saturday, and the last day is Sunday the 31st: the first one must not be lost.
    ({"frequency": "end_of_month", "start_date": "2026-05-30"}, ["2026-05-29", "2026-06-30"]),
    ({"frequency": "twice_monthly", "days": [14, 28], "start_date": "2026-06-13"},
     ["2026-06-12", "2026-06-26", "2026-07-14"]),
    # The 12th is a Friday, and the 14th moves to it as well.
    ({"frequency": "twice_monthly", "days": [12, 14], "start_date": "2026-06-12"},
     ["2026-06-12", "2026-07-10", "2026-07-14"])])
def test_first_date_before_a_weekend(call, accounts, schedule, expected):
    made = call("scheduled.create", **rent(accounts, weekend="before", **schedule))
    assert dates(call, "2026-05-01")[:len(expected)] == expected
    # Saving it again, as a form does, changes nothing.
    call("scheduled.update", id=made["id"], version=made["version"], weekend="before",
         **{key: made[key] for key in schedule})
    assert dates(call, "2026-05-01")[:len(expected)] == expected


def test_yearly_on_a_leap_day(call, accounts):
    call("scheduled.create", **rent(accounts, frequency="yearly", start_date="2028-02-29"))
    seen = [day for year in range(2027, 2033)
            for day in dates(call, f"{year}-02-01", 365) if day.startswith(str(year))]
    assert seen[0] == "2028-02-29"  # later ones stay unposted, so they repeat below
    assert set(dates(call, "2032-01-15", 100)) == {
        "2028-02-29", "2029-02-28", "2030-02-28", "2031-02-28", "2032-02-29"}


def test_end_date_and_count(call, accounts):
    a = call("scheduled.create", **rent(accounts, end_date="2026-03-31"))
    b = call("scheduled.create", **rent(accounts, count=2))
    assert dates(call, "2026-01-01", id=a["id"]) == ["2026-01-31", "2026-02-28", "2026-03-31"]
    assert dates(call, "2026-01-01", id=b["id"]) == ["2026-01-31", "2026-02-28"]
    due = [i for i in call("scheduled.due", today="2026-06-01")["items"]
           if i["scheduled_id"] == b["id"]]
    assert call("scheduled.preview", id=b["id"], frequency="monthly", count=4,
                start_date="2026-01-31")["dates"] == ["2026-01-31", "2026-02-28",
                                                      "2026-03-31", "2026-04-30"]
    call("scheduled.process", items=pick(due[:1]), today="2026-06-01")
    # One of the four is done.
    assert call("scheduled.preview", id=b["id"], frequency="monthly", count=4,
                start_date="2026-01-31")["dates"] == ["2026-02-28", "2026-03-31",
                                                      "2026-04-30"]
    assert call("scheduled.preview", frequency="weekly", start_date="2026-01-01",
                end_date="2026-01-14")["dates"] == ["2026-01-01", "2026-01-08"]
    now = call("scheduled.get", id=b["id"])
    assert (now["count"], now["remaining"], now["next_date"]) == (2, 1, "2026-02-28")
    more = call("scheduled.update", id=b["id"], version=now["version"], count=4)
    assert (more["count"], more["remaining"]) == (4, 3)
    refused(call, "scheduled.update", "invalid", "count", id=b["id"],
            version=more["version"], end_date="2026-09-01")
    dated = call("scheduled.update", id=b["id"], version=more["version"], count=None,
                 end_date="2026-04-30")
    assert dates(call, "2026-01-01", id=b["id"]) == ["2026-02-28", "2026-03-31", "2026-04-30"]
    back = call("scheduled.update", id=b["id"], version=dated["version"], count=3,
                end_date=None)
    assert (back["count"], back["remaining"]) == (3, 2)


def test_post_and_skip(call, accounts):
    before = count(call)
    made = call("scheduled.create", **rent(accounts, notes="Paid by transfer", num="7"))
    due = call("scheduled.due", today="2026-04-15")["items"]
    assert [i["date"] for i in due] == ["2026-01-31", "2026-02-28", "2026-03-31"]
    assert all(i["due"] and i["problem"] is None for i in due)
    items = pick(due)
    items[1]["action"] = "skip"
    done = call("scheduled.process", items=items, today="2026-04-15")
    assert (done["posted"], done["skipped"]) == (2, 1)
    assert [t["date"] for t in done["transactions"]] == ["2026-01-31", "2026-03-31"]
    first = done["transactions"][0]
    assert (first["description"], first["notes"], first["num"], first["currency"]) == (
        "Rent", "Paid by transfer", "7", "USD")
    assert [(s["account_name"], s["value"], s["amount"], s["memo"]) for s in first["splits"]] \
        == [("Expenses:Books", "750.25", "750.25", "Office"),
            ("Expenses:Cable", "49.75", "49.75", ""), (CHECKING, "-800.00", "-800.00", "")]
    assert count(call) == before + 2
    after = call("scheduled.get", id=made["id"])
    assert (after["last_date"], after["next_date"]) == ("2026-03-31", "2026-04-30")
    assert after["version"] == made["version"]
    assert call("scheduled.due", today="2026-04-15")["items"] == []


def test_the_same_occurrence_is_never_posted_twice(call, accounts):
    call("scheduled.create", **rent(accounts))
    items = pick(call("scheduled.due", today="2026-02-01")["items"])
    call("scheduled.process", items=items, today="2026-02-01")
    before = count(call)
    message = refused(call, "scheduled.process", "conflict", "items", items=items,
                      today="2026-02-01")
    assert "already been posted or skipped" in message
    refused(call, "scheduled.process", "conflict", "items", items=pick(
        [{"scheduled_id": items[0]["scheduled_id"], "date": "2026-01-31"}], "skip"))
    assert count(call) == before


def test_order_and_all_or_nothing(call, accounts):
    a = call("scheduled.create", **rent(accounts))
    call("scheduled.create", **rent(accounts, name="Phone"))
    before = count(call)
    due = call("scheduled.due", today="2026-02-28")["items"]
    of_a = [i for i in due if i["scheduled_id"] == a["id"]]
    of_b = [i for i in due if i["scheduled_id"] != a["id"]]
    message = refused(call, "scheduled.process", "conflict", "items",
                      items=pick(of_b) + pick(of_a[1:]))
    assert "2026-01-31 first" in message
    refused(call, "scheduled.process", "conflict", "items", items=pick(of_b) + [
        {"scheduled_id": a["id"], "date": "2026-02-27", "action": "post"}])
    refused(call, "scheduled.process", "not_found", items=pick(of_b) + [
        {"scheduled_id": "0" * 32, "date": "2026-02-27", "action": "post"}])
    refused(call, "scheduled.process", "invalid", "items.1", items=pick(of_b[:1]) * 2)
    refused(call, "scheduled.process", "invalid", "items", items=[])
    assert count(call) == before
    assert call("scheduled.due", today="2026-02-28")["items"] == due
    # Whatever order they arrive in.
    call("scheduled.process", items=pick(reversed(due)))
    assert count(call) == before + 4


def test_restart_between_review_and_post(sample, start):
    client = start(sample)
    accounts = {a["full_name"]: a["id"] for a in client("accounts.list")["items"]}
    client("scheduled.create", **rent(accounts))
    items = pick(client("scheduled.due", today="2026-02-01")["items"])
    client.process.kill()
    client.process.join()
    client = start(sample)
    assert client.ready["ready"], client.ready
    assert client("scheduled.process", items=items, today="2026-02-01")["posted"] == 1
    # The answer never arrived, so the browser asks again after another restart.
    client.process.kill()
    client.process.join()
    client = start(sample)
    before = count(client)
    reply = client.raw("scheduled.process", items=items, today="2026-02-01")
    assert reply["error"]["code"] == "conflict"
    assert count(client) == before
    client.stop()


def test_two_people_at_once(sample, start):
    import threading
    client = start(sample)
    accounts = {a["full_name"]: a["id"] for a in client("accounts.list")["items"]}
    client("scheduled.create", **rent(accounts))
    before = count(client)
    items = pick(client("scheduled.due", today="2026-02-01")["items"])
    replies = []
    threads = [threading.Thread(target=lambda n=n: replies.append(client.raw(
        "scheduled.process", user=f"user{n}", items=items, today="2026-02-01")))
        for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(r["ok"] for r in replies) == [False] * 5 + [True]
    assert count(client) == before + 1
    client.stop()


def test_automatic(call, accounts):
    auto = call("scheduled.create", **rent(accounts, auto_create=True))
    manual = call("scheduled.create", **rent(accounts, name="Phone"))
    before = count(call)
    done = call("scheduled.run_automatic", today="2026-03-01")
    assert (done["posted"], done["problems"]) == (2, [])
    assert call("scheduled.run_automatic", today="2026-03-01")["posted"] == 0
    assert count(call) == before + 2
    left = call("scheduled.due", today="2026-03-01")["items"]
    assert {i["scheduled_id"] for i in left} == {manual["id"]}
    off = call("scheduled.update", id=auto["id"], version=auto["version"], enabled=False)
    assert call("scheduled.run_automatic", today="2026-06-01")["posted"] == 0
    refused(call, "scheduled.process", "conflict", items=[
        {"scheduled_id": auto["id"], "date": "2026-03-31", "action": "post"}])
    call("scheduled.update", id=auto["id"], version=off["version"], enabled=True)
    assert call("scheduled.run_automatic", today="2026-03-31")["posted"] == 1


def test_automatic_for_one(call, accounts):
    one, other = (call("scheduled.create", **rent(accounts, name=name, auto_create=True))
                  for name in ("One", "Other"))
    manual = call("scheduled.create", **rent(accounts, name="By hand"))
    assert call("scheduled.run_automatic", id=one["id"], today="2026-03-01")["posted"] == 2
    assert call("scheduled.run_automatic", id=one["id"], today="2026-03-01")["posted"] == 0
    assert call("scheduled.run_automatic", id=manual["id"], today="2026-03-01")["posted"] == 0
    left = call("scheduled.due", today="2026-03-01")["items"]
    assert {i["scheduled_id"] for i in left} == {other["id"], manual["id"]}
    refused(call, "scheduled.run_automatic", "not_found", id="0" * 32)


def test_account_deleted_elsewhere(call, accounts):
    """The desktop program can delete an account that a scheduled transaction uses."""
    gone = call("accounts.create", name="Gone", type="EXPENSE", currency="USD")["id"]
    made = call("scheduled.create", **rent(accounts, auto_create=True, splits=[
        {"account_id": gone, "value": "5"}, {"account_id": accounts[CHECKING], "value": "-5"}]))
    account = call.book.account(gone)
    account.BeginEdit()
    account.Destroy()
    before = count(call)
    done = call("scheduled.run_automatic", today="2026-02-01")
    assert (done["posted"], [p["problem"] for p in done["problems"]]) == (
        0, ["An account it uses no longer exists."])
    due = call("scheduled.due", today="2026-02-01")["items"]
    refused(call, "scheduled.process", "conflict", "items", items=pick(due))
    assert count(call) == before
    call("scheduled.update", id=made["id"], version=call("scheduled.get", id=made["id"])["version"],
         splits=rent(accounts)["splits"])
    assert call("scheduled.run_automatic", today="2026-02-01")["posted"] == 1


@pytest.mark.parametrize("step", ["planning.process", "native.commit"])
def test_crash_while_posting(sample, step):
    """The transactions are made, and the worker dies before they are saved for good."""
    with Book.open(sample) as book:
        call = Direct(book)
        call("scheduled.create", **rent(ids(call), frequency="daily", start_date="2026-02-01",
                                        auto_create=True))
        before = call("scheduled.list"), call("transactions.list", limit=1000)
    module, name = step.split(".")
    child = subprocess.run([sys.executable, "-c", f"""
import os, sys
from web.engine import native, planning
from web.engine.book import Book
from web.tests.engine.conftest import Direct
real = {step}
def die(*args):
    if {name!r} == "process":
        assert len(real(*args)[0]) == 5
    os._exit(9)
{module}.{name} = die
Direct(Book.open(sys.argv[1]))("scheduled.run_automatic", today="2026-02-05")
""", str(sample)], cwd=Path(__file__).parents[3])
    assert child.returncode == 9
    with Book.open(sample) as book:
        call = Direct(book)
        assert (call("scheduled.list"), call("transactions.list", limit=1000)) == before
        assert call("scheduled.run_automatic", today="2026-02-05")["posted"] == 5
        assert call("scheduled.run_automatic", today="2026-02-05")["posted"] == 0


def test_automatic_reports_what_it_cannot_post(call, accounts):
    call("scheduled.create", **rent(accounts, auto_create=True))
    good = call("scheduled.create", **rent(accounts, name="Phone", auto_create=True, splits=[
        {"account_id": accounts["Expenses:Cable"], "value": "5"},
        {"account_id": accounts[CHECKING], "value": "-5"}]))
    books = call("accounts.get", id=accounts["Expenses:Books"])
    call("accounts.update", id=books["id"], version=books["version"], placeholder=True)
    before = count(call)
    done = call("scheduled.run_automatic", today="2026-02-01")
    assert [p["name"] for p in done["problems"]] == ["Rent"]
    assert "only groups other accounts" in done["problems"][0]["problem"]
    assert done["posted"] == 1 and count(call) == before + 1
    assert call("scheduled.get", id=good["id"])["last_date"] == "2026-01-31"
    due = call("scheduled.due", today="2026-02-01")["items"]
    refused(call, "scheduled.process", "conflict", "items", items=pick(due))
    assert call("scheduled.process", items=pick(due, "skip"))["skipped"] == 1


def test_days_in_advance(call, accounts):
    call("scheduled.create", **rent(accounts, create_days_before=5, remind_days_before=10))
    at = {day: [(i["date"], i["due"]) for i in call("scheduled.due", today=day)["items"]]
          for day in ("2026-01-15", "2026-01-16", "2026-01-25", "2026-01-26")}
    assert at == {"2026-01-15": [], "2026-01-16": [("2026-01-31", False)],
                  "2026-01-25": [("2026-01-31", False)], "2026-01-26": [("2026-01-31", True)]}


def test_post_early(call, accounts):
    call("scheduled.create", **rent(accounts))
    found = call("scheduled.upcoming", today="2026-01-01", days=60)["items"]
    assert [i["due"] for i in found] == [False, False]
    done = call("scheduled.process", items=pick(found[:1]), today="2026-01-01")
    assert done["transactions"][0]["date"] == "2026-01-31"
    assert dates(call, "2026-01-01", 60) == ["2026-02-28"]


def test_template_must_be_sound(call, accounts):
    before = call("scheduled.list")
    for change, field in (
            ([("0", "Expenses:Books"), ("0", CHECKING)], "splits.0.value"),
            ([("10", "Expenses:Books"), ("-9.99", CHECKING)], "splits"),
            ([("10.001", "Expenses:Books"), ("-10.001", CHECKING)], "splits.0.value"),
            ([("10", "Expenses"), ("-10", CHECKING)], None)):
        splits = [{"account_id": accounts[name], "value": value} for value, name in change]
        if field is None:
            account = call("accounts.get", id=accounts["Expenses"])
            if not account["placeholder"]:
                call("accounts.update", id=account["id"], version=account["version"],
                     placeholder=True)
            field = "splits.0.account_id"
        refused(call, "scheduled.create", "invalid", field, **rent(accounts, splits=splits))
    refused(call, "scheduled.create", "invalid", "splits", **rent(accounts, splits=[]))
    for bad, field in (({"frequency": "hourly"}, "frequency"), ({"interval": 0}, "interval"),
                       ({"start_date": "2026-02-30"}, "start_date"),
                       ({"start_date": "1990-01-01"}, "start_date"),
                       ({"end_date": "2025-12-31"}, "end_date"), ({"count": 0}, "count"),
                       ({"count": 2, "end_date": "2027-01-01"}, "count"),
                       ({"name": " "}, "name"), ({"days": [1, 15]}, "days"),
                       ({"frequency": "twice_monthly", "days": [15]}, "days"),
                       ({"frequency": "weekly", "weekend": "after"}, "weekend"),
                       ({"enabled": "yes"}, "enabled")):
        refused(call, "scheduled.create", "invalid", field, **rent(accounts, **bad))
    assert call("scheduled.list") == before


def test_update(call, accounts):
    made = call("scheduled.create", **rent(accounts))
    call("scheduled.process", items=pick(call("scheduled.due", today="2026-02-01")["items"]))
    changed = call("scheduled.update", id=made["id"], version=made["version"],
                   name="New rent", splits=[
                       {"account_id": accounts["Expenses:Books"], "value": "900"},
                       {"account_id": accounts[CHECKING], "value": "-900"}])
    assert [s["value"] for s in changed["splits"]] == ["900.00", "-900.00"]
    assert (changed["name"], changed["description"]) == ("New rent", "Rent")
    refused(call, "scheduled.update", "stale", "version", id=made["id"],
            version=made["version"], name="X")
    weekly = call("scheduled.update", id=made["id"], version=changed["version"],
                  frequency="weekly", start_date="2026-01-05")
    assert weekly["splits"] == changed["splits"]
    assert dates(call, "2026-02-01", 20) == ["2026-02-02", "2026-02-09", "2026-02-16"]
    again = call("scheduled.update", id=made["id"], version=weekly["version"],
                 splits=weekly["splits"], interval=2)
    assert (again["frequency"], again["interval"]) == ("weekly", 2)
    refused(call, "accounts.delete", "conflict", id=accounts["Expenses:Books"],
            version=call("accounts.get", id=accounts["Expenses:Books"])["version"])


def test_repeat_create_and_delete(call, accounts):
    made = call("scheduled.create", **rent(accounts, request_id="form-1"))
    assert call("scheduled.create", **rent(accounts, request_id="form-1")) == made
    assert len(call("scheduled.list")["items"]) == 1
    posted = call("scheduled.process", items=pick(
        call("scheduled.due", today="2026-02-01")["items"]))["transactions"][0]
    refused(call, "scheduled.delete", "stale", "version", id=made["id"], version="old")
    call("scheduled.delete", id=made["id"], version=made["version"])
    refused(call, "scheduled.get", "not_found", id=made["id"])
    assert call("scheduled.upcoming", today="2026-02-01")["items"] == []
    assert call("transactions.get", id=posted["id"]) == posted


def test_reopen_and_no_leftovers(sample):
    book = Book.open(sample)
    call = Direct(book)
    accounts = ids(call)
    keep = call("scheduled.create", **rent(accounts, request_id="form-1", count=9,
                                           weekend="before", create_days_before=3))
    twice = call("scheduled.create", **rent(accounts, name="Twice", frequency="twice_monthly",
                                            days=[1, 31]))
    gone = call("scheduled.create", **rent(accounts, name="Gone"))
    call("scheduled.update", id=keep["id"], version=keep["version"], notes="Changed")
    call("scheduled.process", items=pick(call("scheduled.due", today="2026-01-30")["items"]))
    call("scheduled.delete", id=gone["id"], version=gone["version"])
    before = call("scheduled.list"), call("transactions.list", limit=1000)
    book.close()
    with Book.open(sample) as book:
        call = Direct(book)
        assert (call("scheduled.list"), call("transactions.list", limit=1000)) == before
        assert {i["id"] for i in before[0]["items"]} == {keep["id"], twice["id"]}
    with sqlite3.connect(sample) as db:
        templates = db.execute("SELECT count(*) FROM accounts WHERE parent_guid = (SELECT "
                               "root_template_guid FROM books)").fetchone()[0]
        # Each split points at an account and a transaction that exist.
        orphans = db.execute(
            "SELECT count(*) FROM splits WHERE account_guid NOT IN (SELECT guid FROM accounts)"
            " OR tx_guid NOT IN (SELECT guid FROM transactions)").fetchone()[0]
        recurrences = db.execute("SELECT count(*) FROM recurrences").fetchone()[0]
    assert (templates, orphans, recurrences) == (2, 0, 3)


def close(call, date):
    call("book.update_settings", version=call("book.settings")["version"], closed_through=date)


def test_closed_period(call, accounts):
    call("scheduled.create", **rent(accounts, auto_create=True))
    phone = call("scheduled.create", **rent(accounts, name="Phone", auto_create=True,
                                            start_date="2026-03-05"))
    close(call, "2026-01-31")
    before = count(call)
    due = [i for i in call("scheduled.due", today="2026-03-10")["items"] if i["name"] == "Rent"]
    assert [i["date"] for i in due] == ["2026-01-31", "2026-02-28"]
    refused(call, "scheduled.process", "conflict", "items.0.date", items=pick(due))
    done = call("scheduled.run_automatic", today="2026-03-10")
    assert [p["name"] for p in done["problems"]] == ["Rent"]
    assert "closed through 2026-01-31" in done["problems"][0]["problem"]
    assert [t["date"] for t in done["transactions"]] == ["2026-03-05"]
    assert count(call) == before + 1
    # Skipping the closed one lets the rest go on.
    call("scheduled.process", items=pick(due[:1], "skip"))
    done = call("scheduled.run_automatic", today="2026-03-10")
    assert (done["posted"], done["problems"]) == (1, [])
    assert call("scheduled.get", id=phone["id"])["last_date"] == "2026-03-05"
