"""Matching and adding statement rows, against a real book."""
import time

import pytest

pytest.importorskip("gnucash", reason="the engine is not installed; source web/env.sh")

from web.engine import ops_import  # noqa: E402
from web.engine.errors import OpError  # noqa: E402


def row(number, day, value, description="CORNER CAFE", fitid="", **extra):
    return {"row": number, "date": day, "amount": value, "description": description, "memo": "", "num": "",
            "fitid": fitid, "category": ""} | extra


@pytest.fixture
def bank(small):
    small.bank = small.ids["Checking"]

    def prepare(rows, posted=None):
        items = small("import.prepare", id=small.bank, rows=rows, posted=posted)["items"]
        assert [item["row"] for item in items] == [r["row"] for r in rows]
        return items

    def confirm(rows, draft="d1", **extra):
        full = [{"action": "add", "account_id": small.ids["Food"], "match_id": None} | r for r in rows]
        return small("import.confirm", id=small.bank, draft_id=draft, rows=full, **extra)
    small.prepare, small.confirm = prepare, confirm
    small.kinds = lambda rows, posted=None: [i["match"] and i["match"]["kind"] for i in prepare(rows, posted)]
    small.count = lambda: len(small("transactions.list", limit=1000)["items"])
    return small


TWINS = [row(0, "2026-01-05", "-4.50", fitid="A"), row(1, "2026-01-05", "-4.50", fitid="B")]


def test_adds_and_survives_reopening(bank):
    result = bank.confirm([row(0, "2026-01-05", "-4.50", fitid="A", memo="Card 1", num="7"),
                           row(1, "2026-01-06", "2500.00", "PAY", account_id=bank.ids["Pay"])],
                          bank_id=["999", "", "111"])
    assert [made["row"] for made in result["created"]] == [0, 1]
    bank.reopen()
    assert (bank.balance(), bank.balance("Food"), bank.balance("Pay")) == ("2495.50", "4.50", "-2500.00")
    shown = bank("transactions.get", id=result["created"][0]["transaction_id"])
    split = next(s for s in shown["splits"] if s["id"] == result["created"][0]["split_id"])
    assert (shown["date"], shown["description"], shown["num"]) == ("2026-01-05", "CORNER CAFE", "7")
    assert (split["memo"], split["reconcile"], split["account_id"]) == ("Card 1", "c", bank.bank)
    # The bank's id is in the slot GnuCash's own importer uses.
    assert bank.kinds([row(0, "2026-01-05", "-4.50", fitid="A")]) == ["imported"]
    engine_split = bank.call.book.account(bank.bank).GetSplitList()[0]
    assert engine_split.GetOnlineID() == "A"
    assert bank("import.find_account", bank_id=["999", "", "111"]) == {"account_id": bank.bank}
    assert bank("import.find_account", bank_id=["999", "", "112"]) == {"account_id": None}
    assert bank("import.find_account", bank_id=["", "", ""]) == {"account_id": None}


def test_twins_are_both_kept_and_both_recognised(bank):
    assert bank.kinds(TWINS) == [None, None]
    bank.confirm(TWINS)
    assert bank.balance() == "-9.00"
    bank.reopen()
    assert bank.kinds(TWINS) == ["imported", "imported"]
    third = row(2, "2026-01-05", "-4.50", fitid="C")
    assert bank.kinds([*TWINS, third]) == ["imported", "imported", None]


def test_twins_without_bank_ids(bank):
    plain = [row(n, "2026-01-05", "-4.50") for n in range(2)]
    result = bank.confirm(plain)
    assert len(result["created"]) == 2
    assert bank.kinds(plain) == ["same", "same"]
    assert bank.kinds([*plain, row(2, "2026-01-05", "-4.50")]) == ["same", "same", None]


def test_entered_by_hand_first(bank):
    mine = bank.add("2026-01-04", "-4.50", description="Coffee")
    today = bank.add("2026-01-05", "-9.00", description="Lunch")
    items = bank.prepare([row(0, "2026-01-05", "-4.50", fitid="A"), row(1, "2026-01-05", "-9.00", fitid="B"),
                          row(2, "2026-01-09", "-9.00", fitid="C")])
    assert [(i["match"] or {}).get("kind") for i in items] == ["near", "same", None]
    assert [i["match"]["split_id"] for i in items[:2]] == [mine, today]
    before = bank.count()
    result = bank.confirm([row(0, "2026-01-05", "-4.50", fitid="A", action="match", match_id=mine)])
    assert (result["created"], result["matched"][0]["split_id"], bank.count()) == ([], mine, before)
    bank.reopen()
    assert bank.kinds([row(0, "2026-01-05", "-4.50", fitid="A")]) == ["imported"]
    assert bank.flags() == ["c", "n"]


def test_matching_leaves_a_reconciled_split_reconciled(bank):
    mine = bank.add("2026-01-05", "-4.50")
    bank("reconcile.finish", id=bank.bank, statement_date="2026-01-31", ending_balance="-4.50", split_ids=[mine])
    bank.confirm([row(0, "2026-01-05", "-4.50", fitid="A", action="match", match_id=mine)])
    assert bank.flags() == ["y"]


def test_near_dates(bank):
    bank.add("2026-01-10", "-4.50")
    assert bank.kinds([row(0, "2026-01-14", "-4.50")]) == ["near"]
    assert bank.kinds([row(0, "2026-01-06", "-4.50")]) == ["near"]
    assert bank.kinds([row(0, "2026-01-15", "-4.50")]) == [None]
    assert bank.kinds([row(0, "2026-01-10", "-4.51")]) == [None]
    assert bank.kinds([row(0, "2026-01-10", "4.50")]) == [None]
    # The row on the same day has the better claim, whatever the order.
    assert bank.kinds([row(0, "2026-01-09", "-4.50"), row(1, "2026-01-10", "-4.50")]) == [None, "same"]


def test_earlier_statement_rows_only_match_their_own_date(bank):
    """Monday's coffee came from a CSV. Tuesday's is a different coffee."""
    made = bank.confirm([row(0, "2026-01-05", "-4.50")])["created"][0]["split_id"]
    tuesday = [row(0, "2026-01-06", "-4.50")]
    assert bank.kinds(tuesday) == ["near"]
    assert bank.kinds(tuesday, {made: "2026-01-05"}) == [None]
    assert bank.kinds([row(0, "2026-01-05", "-4.50")], {made: "2026-01-05"}) == ["imported"]


def test_bank_changed_the_amount(bank):
    bank.confirm([row(0, "2026-01-05", "-4.50", fitid="A")])
    assert bank.kinds([row(0, "2026-01-05", "-5.50", fitid="A")]) == ["changed"]


def test_confirming_again_adds_nothing(bank):
    first = bank.confirm(TWINS)
    before = bank("transactions.list")
    assert bank.confirm(TWINS) == first
    assert bank("transactions.list") == before
    # Someone else pressing the button is still the same import.
    rows = [r | {"action": "add", "account_id": bank.ids["Food"], "match_id": None} for r in TWINS]
    assert bank.call("import.confirm", user="other", id=bank.bank, draft_id="d1", rows=rows) == first


def test_same_file_confirmed_by_two_people(bank):
    """Both reviewed it before either confirmed. The second is told to look again."""
    bank.confirm(TWINS, "d1")
    for rows in (TWINS, [r | {"fitid": ""} for r in TWINS]):
        with pytest.raises(OpError) as caught:
            bank.confirm(rows, "d2")
        assert caught.value.code == "stale"
    assert bank.count() == 2
    # Shown the match and adding it anyway is a choice.
    shown = bank.prepare(TWINS)
    bank.confirm([r | {"match_id": i["match"]["split_id"]} for r, i in zip(TWINS, shown)], "d2")
    assert bank.count() == 4


def test_one_bad_row_stops_all(bank):
    good = row(0, "2026-01-05", "-4.50")
    bank("accounts.create", name="Group", type="EXPENSE", placeholder=True)
    group = next(a for a in bank("accounts.list")["items"] if a["name"] == "Group")["id"]
    euro = bank("accounts.create", name="Euro", type="BANK", currency="EUR")["id"]
    for bad, field in (({"account_id": None}, "rows.1.account_id"), ({"account_id": bank.bank}, "rows.1.account_id"),
                       ({"account_id": group}, "rows.1.account_id"), ({"account_id": euro}, "rows.1.account_id"),
                       ({"amount": "1.005"}, "rows.1.amount"), ({"date": "2026-02-30"}, "rows.1.date"),
                       ({"description": "a\0b"}, "rows.1.description"), ({"action": "guess"}, "rows.1.action"),
                       ({"action": "match", "match_id": "0" * 32}, "rows.1")):
        with pytest.raises(OpError) as caught:
            bank.confirm([good, row(1, "2026-01-06", "-5.00") | bad])
        assert caught.value.field == field
        assert bank.count() == 0


def test_two_rows_cannot_match_one_split(bank):
    mine = bank.add("2026-01-05", "-4.50")
    with pytest.raises(OpError):
        bank.confirm([r | {"action": "match", "match_id": mine} for r in TWINS])


def test_failure_half_way_saves_nothing(bank, monkeypatch):
    real, calls = ops_import.native_bank.learn_account, []

    def fail(*args):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("engine trouble")
        return real(*args)
    monkeypatch.setattr(ops_import.native_bank, "learn_account", fail)
    with pytest.raises(RuntimeError):
        bank.confirm(TWINS)
    monkeypatch.undo()
    bank.reopen()
    assert (bank.count(), bank.balance()) == (0, "0.00")
    assert len(bank.confirm(TWINS)["created"]) == 2


def test_learns_accounts(bank):
    new = [row(0, "2026-03-02", "-7.00", "CORNER CAFE #12"), row(1, "2026-03-03", "3000.00", "EMPLOYER PAY"),
           row(2, "2026-03-04", "-1.00", "UNKNOWN PLACE")]
    assert [i["suggested_account_id"] for i in bank.prepare(new)] == [None] * 3
    bank.confirm([row(0, "2026-01-05", "-4.50", "CORNER CAFE #7"),
                  row(1, "2026-01-08", "2500.00", "EMPLOYER PAY", account_id=bank.ids["Pay"])])
    bank.reopen()
    suggested = [i["suggested_account_id"] for i in bank.prepare(new)]
    assert suggested == [bank.ids["Food"], bank.ids["Pay"], None]
    # The same data drives the desktop program's importer.
    from web.engine import native_bank
    account = bank.call.book.account(bank.bank)
    assert native_bank.suggest_account(account, ["CORNER"]) == bank.ids["Food"]


def test_suggestions_that_cannot_be_used_are_dropped(bank):
    bank.confirm([row(0, "2026-01-05", "-4.50")])
    food = bank("accounts.get", id=bank.ids["Food"])
    bank("accounts.update", id=food["id"], version=food["version"], placeholder=True)
    assert bank.prepare([row(0, "2026-03-05", "-4.50")])[0]["suggested_account_id"] is None


def test_category_names(bank):
    items = bank.prepare([row(0, "2026-01-05", "-1.00", category="food"), row(1, "2026-01-06", "-2.00", category="No"),
                          row(2, "2026-01-07", "-3.00", category="Checking")])
    assert [i["suggested_account_id"] for i in items] == [bank.ids["Food"], None, None]


def test_words_with_slashes_and_accents_survive(bank):
    text = "ACH/WEB 12/31 Café Zoë / x"
    bank.confirm([row(0, "2026-01-05", "-4.50", text)])
    bank.reopen()
    assert bank.prepare([row(0, "2026-03-06", "-9.50", text)])[0]["suggested_account_id"] == bank.ids["Food"]


def test_prepare_reports_rows_the_currency_cannot_hold(bank):
    items = bank.prepare([row(0, "2026-01-05", "0.125"), row(1, "2026-01-05", "9" * 17), row(2, "2026-01-05", "1.00")])
    assert [bool(i["problem"]) for i in items] == [True, True, False]


def test_wrong_accounts(bank):
    euro = bank("accounts.create", name="Euro", type="BANK", currency="EUR")["id"]
    owed = bank("accounts.create", name="Owed", type="RECEIVABLE")["id"]
    for id, currency in ((euro, "USD"), (owed, "USD")):
        with pytest.raises(OpError) as caught:
            bank("import.prepare", id=id, rows=[], currency=currency)
        assert caught.value.field == "account_id"


def test_large_statement_is_quick_enough(bank):
    names = [f"SHOP {n} STREET {n % 40}" for n in range(200)]
    rows = [row(n, f"2026-{n % 12 + 1:02}-{n % 28 + 1:02}", f"-{n + 1}.{n % 100:02}", names[n % 200], f"ID{n}")
            for n in range(2000)]
    start = time.monotonic()
    bank.prepare(rows)
    prepared = time.monotonic()
    bank.confirm(rows)
    confirmed = time.monotonic()
    again = bank.kinds(rows)
    print(f"prepare {prepared - start:.1f}s confirm {confirmed - prepared:.1f}s again {time.monotonic() - confirmed:.1f}s")
    assert set(again) == {"imported"}
    assert time.monotonic() - start < 60


def test_closed_period(bank):
    bank.confirm([row(0, "2026-01-05", "-4.50", fitid="A")])
    old = bank.kinds([row(0, "2026-01-05", "-4.50", fitid="A")])
    bank("book.update_settings", version=bank("book.settings")["version"], closed_through="2026-01-31")
    rows = [row(0, "2026-02-01", "-1.00"), row(1, "2026-01-31", "-2.00")]
    with pytest.raises(OpError) as error:
        bank.confirm(rows, draft="d2")
    assert (error.value.code, error.value.field) == ("conflict", "rows.1")
    assert bank.balance() == "-4.50"
    bank.confirm(rows[:1], draft="d2")
    assert bank.balance() == "-5.50"
    # What is there already is still recognised, but matching would change it.
    assert bank.kinds([row(0, "2026-01-05", "-4.50", fitid="A")]) == old == ["imported"]
