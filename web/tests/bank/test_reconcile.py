"""Reconciling, against a real book."""
import random
import time
from decimal import Decimal

import pytest

pytest.importorskip("gnucash", reason="the engine is not installed; source web/env.sh")

from web.engine import ops_reconcile  # noqa: E402
from web.engine.errors import EngineFault, OpError  # noqa: E402


@pytest.fixture
def account(small):
    small.bank = small.ids["Checking"]
    small.opening = small.add("2026-01-01", "1000.00", "Opening")
    small.cafe = small.add("2026-01-05", "-4.50")
    small.shop = small.add("2026-01-20", "-95.55")
    small.late = small.add("2026-02-03", "-10.00")
    return small


def finish(book, day, ending, splits):
    return book("reconcile.finish", id=book.bank, statement_date=day, ending_balance=ending, split_ids=splits)


def refused(book, code, op, **args):
    before = (book("transactions.list", limit=1000), book("reconcile.info", id=book.bank))
    with pytest.raises(OpError) as caught:
        book(op, id=book.bank, **args)
    assert caught.value.code == code
    assert (book("transactions.list", limit=1000), book("reconcile.info", id=book.bank)) == before
    return caught.value


def test_status(account):
    def status(**marks):
        return account("reconcile.status", id=account.bank, statement_date="2026-01-31", ending_balance="995.50",
                       marks={getattr(account, name): value for name, value in marks.items()})
    shown = status()
    assert [item["amount"] for item in shown["items"]] == ["1000.00", "-4.50", "-95.55"]  # not February
    assert (shown["starting_balance"], shown["cleared_balance"], shown["difference"]) == ("0.00", "0.00", "995.50")
    assert status(opening=True)["difference"] == "-4.50"
    assert status(opening=True, cafe=True)["difference"] == "0.00"
    assert status(opening=True, cafe=True, late=True)["difference"] == "0.00"  # after the statement
    assert shown["items"][1]["transfer_label"] == "Food"


def test_cleared_in_the_book_starts_ticked_and_can_be_unticked(account):
    fee = account.add("2026-01-31", "-1.00", "Fees", reconcile="c")
    args = {"id": account.bank, "statement_date": "2026-01-31", "ending_balance": "0.00"}
    assert account("reconcile.status", **args)["difference"] == "1.00"
    assert account("reconcile.status", **args, marks={fee: False})["difference"] == "0.00"


def test_finish_and_reopen(account):
    result = finish(account, "2026-01-31", "995.50", [account.opening, account.cafe])
    assert result["count"] == 2
    account.reopen()
    assert account.flags() == ["y", "y", "n", "n"]
    assert account("reconcile.info", id=account.bank)["last_date"] == "2026-01-31"
    shown = account("accounts.get", id=account.bank)
    assert (shown["reconciled_balance"], shown["balance"]) == ("995.50", "889.95")
    next_one = account("reconcile.status", id=account.bank, statement_date="2026-02-28", ending_balance="889.95")
    assert (next_one["starting_balance"], next_one["difference"]) == ("995.50", "-105.55")
    # The other side of a reconciled transaction is not touched.
    assert set(account.flags("Food")) == {"n"}


def test_repeat_changes_nothing(account):
    first = finish(account, "2026-01-31", "995.50", [account.opening, account.cafe])
    before = account("transactions.list", limit=1000)
    assert finish(account, "2026-01-31", "995.50", [account.cafe, account.opening]) == first
    assert account("transactions.list", limit=1000) == before


@pytest.mark.parametrize("ending", ["995.51", "995.49", "-995.50", "0.00"])
def test_a_cent_off_is_refused(account, ending):
    error = refused(account, "conflict", "reconcile.finish", statement_date="2026-01-31", ending_balance=ending,
                    split_ids=[account.opening, account.cafe])
    assert "difference" in error.message


def test_refusals(account):
    def no(code, day="2026-01-31", ending="1000.00", splits=(account.opening,)):
        return refused(account, code, "reconcile.finish", statement_date=day, ending_balance=ending,
                       split_ids=list(splits))
    no("stale", ending="990.00", splits=[account.opening, account.late])  # dated after the statement
    no("stale", splits=[account.opening, "0" * 32])
    no("invalid", ending="1000.005")
    no("invalid", day="2026-02-30")
    finish(account, "2026-01-31", "1000.00", [account.opening])
    no("stale", ending="1995.50", splits=[account.opening, account.cafe])  # already reconciled
    no("invalid", day="2026-01-30", ending="995.50", splits=[account.cafe])  # before the last one


def test_empty_statement(account):
    finish(account, "2026-01-31", "1000.00", [account.opening])
    finish(account, "2026-02-28", "1000.00", [])
    items = account("reconcile.history", id=account.bank)["items"]
    assert [(i["statement_date"], i["count"]) for i in items] == [("2026-02-28", 0), ("2026-01-31", 1)]


def test_history_and_undo(account):
    finish(account, "2026-01-31", "995.50", [account.opening, account.cafe])
    finish(account, "2026-02-28", "889.95", [account.shop, account.late])
    items = account("reconcile.history", id=account.bank)["items"]
    assert [(i["statement_date"], i["count"], i["change"], i["reconciled_balance"]) for i in items] == [
        ("2026-02-28", 2, "-105.55", "889.95"), ("2026-01-31", 2, "995.50", "995.50")]
    version = account("reconcile.info", id=account.bank)["version"]
    refused(account, "stale", "reconcile.undo", statement_date="2026-01-31", version=version)
    refused(account, "stale", "reconcile.undo", statement_date="2026-02-28", version="old")
    result = account("reconcile.undo", id=account.bank, statement_date="2026-02-28", version=version)
    assert (result["last_date"], result["reconciled_balance"], result["count"]) == ("2026-01-31", "995.50", 2)
    # Sent twice by mistake, it must not take back January too.
    refused(account, "stale", "reconcile.undo", statement_date="2026-02-28", version=version)
    account.reopen()
    assert account.flags() == ["y", "y", "c", "c"]
    account("reconcile.undo", id=account.bank, statement_date="2026-01-31",
            version=account("reconcile.info", id=account.bank)["version"])
    account.reopen()
    info = account("reconcile.info", id=account.bank)
    assert (info["last_date"], info["reconciled_balance"]) == (None, "0.00")
    assert account("reconcile.history", id=account.bank)["items"] == []
    refused(account, "conflict", "reconcile.undo", statement_date="2026-01-31", version=info["version"])
    finish(account, "2026-01-15", "995.50", [account.opening, account.cafe])  # free to start over


def test_undo_keeps_the_other_reconcile_settings(account):
    from gnucash import gnucash_core_c as c
    bank = account.call.book.account(account.bank)
    c.xaccAccountSetReconcileChildrenStatus(bank.instance, True)
    finish(account, "2026-01-31", "1000.00", [account.opening])
    account("reconcile.undo", id=account.bank, statement_date="2026-01-31",
            version=account("reconcile.info", id=account.bank)["version"])
    account.reopen()
    bank = account.call.book.account(account.bank)
    assert c.xaccAccountGetReconcileChildrenStatus(bank.instance)
    assert c.xaccAccountGetReconcileLastDate(bank.instance)[0] is False


def test_failure_half_way_saves_nothing(account, monkeypatch):
    calls, real = [], ops_reconcile.noon

    def fail(day):
        calls.append(day)
        if len(calls) > 2:
            raise RuntimeError("engine trouble")
        return real(day)
    monkeypatch.setattr(ops_reconcile, "noon", fail)
    with pytest.raises(RuntimeError):
        finish(account, "2026-01-31", "899.95", [account.opening, account.cafe, account.shop])
    monkeypatch.undo()
    account.reopen()
    assert account.flags() == ["n"] * 4
    assert account("reconcile.info", id=account.bank)["last_date"] is None


def test_wrong_final_balance_is_caught(account, monkeypatch):
    def meddle(_):
        account.call.book.account(account.bank).GetSplitList()[2].SetReconcile("y")
    monkeypatch.setattr(ops_reconcile.c, "xaccAccountClearReconcilePostpone", meddle)
    with pytest.raises(EngineFault):
        finish(account, "2026-01-31", "995.50", [account.opening, account.cafe])
    account.reopen()
    assert account.flags() == ["n"] * 4


def test_void_transactions_are_left_out(account):
    args = {"id": account.bank, "statement_date": "2026-01-31", "ending_balance": "0"}
    item = account("reconcile.status", **args)["items"][1]
    shown = account("transactions.get", id=item["transaction_id"])
    account("transactions.void", id=shown["id"], version=shown["version"], reason="Mistake")
    assert [i["amount"] for i in account("reconcile.status", **args)["items"]] == ["1000.00", "-95.55"]


def test_credit_card(small):
    small.bank = small.ids["Visa"]
    one = small.add("2026-01-05", "-20.10", account="Visa")
    two = small.add("2026-01-06", "-0.20", account="Visa")
    finish(small, "2026-01-31", "-20.30", [one, two])
    assert small("accounts.get", id=small.bank)["reconciled_balance"] == "-20.30"


def test_suggest(account):
    def suggest(ending):
        found = account("reconcile.suggest", id=account.bank, statement_date="2026-01-31", ending_balance=ending)
        return found["split_ids"] and set(found["split_ids"])
    assert suggest("995.50") == {account.opening, account.cafe}
    assert suggest("123.45") is None
    account.add("2026-01-06", "-4.50")
    assert suggest("995.50") is None  # either cafe would do
    fee = account.add("2026-01-31", "-1.00", "Fees", reconcile="c")
    assert suggest("999.00") == {account.opening, fee}
    assert suggest("-1.00") == {fee}


def test_suggest_gives_up_in_time(account):
    for day in range(60):
        account.add(f"2026-01-{day % 28 + 1:02}", f"-{(day + 7) ** 3}.{day:02}")
    start = time.monotonic()
    account("reconcile.suggest", id=account.bank, statement_date="2026-01-31", ending_balance="-500000.01")
    assert time.monotonic() - start < 6


def test_random_statements_add_up_to_the_cent(small):
    small.bank, pick = small.ids["Checking"], random.Random(5)
    total, waiting = Decimal(0), []
    for month in range(1, 7):
        for _ in range(12):
            value = Decimal(pick.randrange(-99999, 99999) or 1) / 100
            waiting.append((small.add(f"2026-{month:02}-{pick.randrange(1, 28):02}", f"{value:.2f}"), value))
        chosen = [each for each in waiting if pick.random() < 0.7]
        waiting = [each for each in waiting if each not in chosen]
        total += sum(value for _, value in chosen)
        shown = small("reconcile.status", id=small.bank, statement_date=f"2026-{month:02}-28",
                      ending_balance=f"{total:.2f}", marks={split: True for split, _ in chosen})
        assert shown["difference"] == "0.00"
        finish(small, f"2026-{month:02}-28", f"{total:.2f}", [split for split, _ in chosen])
    small.reopen()
    assert small("accounts.get", id=small.bank)["reconciled_balance"] == f"{total:.2f}"
    assert small("reconcile.history", id=small.bank)["items"][0]["reconciled_balance"] == f"{total:.2f}"
