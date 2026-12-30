import ctypes
import datetime

import gnucash
import pytest

from web.engine import native
from web.engine.book import Book

from .conftest import Direct, everything, ids, purchase
from .test_accounts import refused

CHECKING = "Assets:Current Assets:Checking Account"


def balances(call):
    return {a["full_name"]: a["balance"] for a in call("accounts.list")["items"]}


@pytest.fixture
def made(call):
    return call("transactions.create", **purchase(ids(call)))


def reconcile(call, transaction, index):
    """Mark a split reconciled the way the engine does; there is no operation for it here."""
    split = call.book.transaction(transaction["id"]).GetSplitList()[index]
    split.SetReconcile("y")
    return call("transactions.get", id=transaction["id"])


def edit(call, transaction, **changes):
    return call("transactions.update", id=transaction["id"], version=transaction["version"],
                **changes)


def test_many_splits(call):
    accounts = ids(call)
    splits = [{"account_id": accounts["Expenses:Books"], "value": f"{n}.{n:02d}",
               "memo": f"line {n}"} for n in range(1, 60)]
    total = sum(n * 101 for n in range(1, 60))
    splits.append({"account_id": accounts[CHECKING], "value": f"-{total // 100}.{total % 100:02d}"})
    made = call("transactions.create", date="2026-01-31", splits=splits)
    assert [(s["value"], s["memo"]) for s in made["splits"][:-1]] == [
        (s["value"], s["memo"]) for s in splits[:-1]]


@pytest.mark.parametrize("cents", ["0.01", "0.07", "0.29", "1.10", "2.67", "4.35", "1.15",
                                   "99999999999.99", "1005.01"])
def test_awkward_cents(call, cents):
    accounts = ids(call)
    account = call("accounts.create", name="Exact", type="EXPENSE")
    for _ in range(3):
        call("transactions.create", date="2026-01-01", splits=[
            {"account_id": account["id"], "value": cents},
            {"account_id": accounts[CHECKING], "value": f"-{cents}"}])
    three = 3 * int(cents.replace(".", ""))
    assert call("accounts.get", id=account["id"])["balance"] == (
        f"{three // 100}.{three % 100:02d}")


@pytest.mark.parametrize("change, field", [
    ({"value": "60.01"}, "splits"), ({"value": "60.005"}, "splits.0.value"),
    ({"value": 60.0}, "splits.0.value"), ({"value": None}, "splits.0.value"),
    ({"account_id": "f" * 32}, "splits.0.account_id"),
    ({"account_id": None}, "splits.0.account_id"),
    ({"amount": "61.00"}, "splits.0.amount"), ({"reconcile": "y"}, "splits.0.reconcile"),
    ({"id": "f" * 32}, "splits.0.id"), ({"surprise": 1}, "splits.0"),
    ({"memo": "\0"}, "splits.0.memo")])
def test_bad_split_changes_nothing(call, sample, change, field):
    body = purchase(ids(call))
    body["splits"][0] |= change
    files = [sample, sample.with_name(sample.name + "-wal")]
    on_disk = [f.read_bytes() for f in files]
    refused(call, "invalid", "transactions.create", field, **body)
    assert [f.read_bytes() for f in files] == on_disk
    made = call("transactions.create", **purchase(ids(call)))
    refused(call, "invalid", "transactions.update", field, id=made["id"],
            version=made["version"], splits=body["splits"])


@pytest.mark.parametrize("change, field", [
    ({"date": "2026-02-30"}, "date"), ({"splits": []}, "splits"), ({"splits": "x"}, "splits"),
    ({"splits": [5]}, "splits.0"), ({"currency": "ZZZ"}, "currency"),
    ({"description": "\0"}, "description"), ({"request_id": ""}, "request_id")])
def test_bad_transaction_changes_nothing(call, change, field):
    refused(call, "invalid", "transactions.create", field, **purchase(ids(call)) | change)


def test_amounts_too_large_to_add_up(call):
    """Each is allowed and they balance, but the engine would lose count and add a split."""
    accounts = ids(call)
    splits = [{"account_id": accounts["Expenses:Books"], "value": f"{sign}999999999999999.99"}
              for sign in ("", "-") for _ in range(100)]
    refused(call, "invalid", "transactions.create", "splits", date="2026-01-01", splits=splits)
    made = call("transactions.create", date="2026-01-01", splits=[splits[0], splits[-1]])
    refused(call, "invalid", "transactions.update", "splits", id=made["id"],
            version=made["version"], splits=splits)


def test_unknown_argument_and_operation(call):
    refused(call, "invalid", "transactions.create", color="red", **purchase(ids(call)))
    refused(call, "invalid", "transactions.explode")


def test_accounts_that_cannot_be_posted_to(call):
    accounts = ids(call)
    for account in (call("accounts.create", name="Group", type="EXPENSE", placeholder=True),
                    call("accounts.create", name="Owed", type="RECEIVABLE")):
        body = purchase(accounts)
        body["splits"][0]["account_id"] = account["id"]
        refused(call, "invalid", "transactions.create", "splits.0.account_id", **body)


def test_edit(call, made):
    accounts = ids(call)
    first, second, third = made["splits"]
    edited = edit(call, made, date="2026-03-06", description="Changed", num="5", notes="n",
                  splits=[first | {"value": "70.10", "amount": "70.10", "memo": "m"},
                          third | {"value": "-75.15", "amount": None},
                          {"account_id": accounts["Expenses:Gifts"], "value": "5.05"}])
    assert edited["id"] == made["id"] and edited["version"] != made["version"]
    assert (edited["date"], edited["description"], edited["num"], edited["notes"]) == (
        "2026-03-06", "Changed", "5", "n")
    assert {(s["account_name"], s["value"]) for s in edited["splits"]} == {
        ("Expenses:Books", "70.10"), (CHECKING, "-75.15"), ("Expenses:Gifts", "5.05")}
    kept = {s["id"] for s in edited["splits"]}
    assert first["id"] in kept and third["id"] in kept and second["id"] not in kept
    now = balances(call)
    assert (now["Expenses:Books"], now["Expenses:Cable"], now["Expenses:Gifts"]) == (
        "70.10", "0.00", "5.05")


def test_edit_moves_a_split_to_another_account(call, made):
    accounts = ids(call)
    splits = made["splits"]
    splits[0]["account_id"] = accounts["Expenses:Gifts"]
    edit(call, made, splits=splits)
    now = balances(call)
    assert (now["Expenses:Books"], now["Expenses:Gifts"]) == ("0.00", "60.00")


def test_partial_edit_keeps_the_rest(call, made):
    edited = edit(call, made, num="8")
    assert {k: v for k, v in edited.items() if k not in ("num", "version")} == {
        k: v for k, v in made.items() if k not in ("num", "version")}
    assert edit(call, edited, splits=edited["splits"]) == edited


def test_stale_edit_is_refused(call, made):
    edit(call, made, description="Someone else")
    for op, extra in (("transactions.update", {"description": "Mine"}),
                      ("transactions.delete", {}), ("transactions.void", {"reason": "x"})):
        refused(call, "stale", op, "version", id=made["id"], version=made["version"], **extra)


def test_delete(call, made):
    before = balances(call)[CHECKING]
    call("transactions.delete", id=made["id"], version=made["version"])
    refused(call, "not_found", "transactions.get", id=made["id"])
    assert float(balances(call)[CHECKING]) == float(before) + 100


def test_void_and_restore(call, made):
    made = edit(call, made, notes="Keep me")
    full = balances(call)
    refused(call, "invalid", "transactions.void", "reason", id=made["id"],
            version=made["version"], reason=" ")
    void = call("transactions.void", id=made["id"], version=made["version"], reason="Twice")
    assert (void["void"], void["void_reason"]) == (True, "Twice")
    assert {s["value"] for s in void["splits"]} == {"0.00"}
    assert balances(call)["Expenses:Books"] == "0.00"
    for op, extra in (("transactions.update", {"num": "1"}), ("transactions.delete", {}),
                      ("transactions.void", {"reason": "x"})):
        refused(call, "conflict", op, id=void["id"], version=void["version"], **extra)
    assert call("transactions.unvoid", id=void["id"], version=void["version"]) == made
    assert balances(call) == full
    refused(call, "conflict", "transactions.unvoid", id=made["id"], version=made["version"])


def test_reconciled_splits_need_confirmation(call, made):
    made = reconcile(call, made, 2)
    accounts = ids(call)
    first, second, third = made["splits"]
    assert third["reconcile"] == "y"
    other = [first | {"value": "61.00", "amount": None}, second]
    changes = [
        other + [third | {"value": "-101.00", "amount": None}],
        [first, second, third | {"account_id": accounts["Assets:Current Assets:Cash in Wallet"]}],
        [first, second, {k: third[k] for k in ("account_id", "value")}],
        [first, second, third | {"reconcile": "n"}]]
    key = {"id": made["id"], "version": made["version"]}
    for splits in changes:
        refused(call, "conflict", "transactions.update", "confirm_reconciled", splits=splits, **key)
    refused(call, "conflict", "transactions.delete", "confirm_reconciled", **key)
    refused(call, "conflict", "transactions.void", "confirm_reconciled", reason="x", **key)

    # Changes that leave the reconciled split alone are ordinary edits.
    made = edit(call, made, description="Fine", splits=[
        first | {"value": "50.00", "amount": None}, second | {"value": "50.00", "amount": None},
        third])
    assert made["splits"][2] == third
    made = edit(call, made, confirm_reconciled=True, splits=[
        made["splits"][0], made["splits"][1] | {"value": "51.00", "amount": None},
        third | {"value": "-101.00", "amount": None}])
    assert (made["splits"][2]["value"], made["splits"][2]["reconcile"]) == ("-101.00", "n")
    made = reconcile(call, made, 2)
    call("transactions.delete", id=made["id"], version=made["version"], confirm_reconciled=True)


def test_two_currencies(call):
    accounts = ids(call)
    euro = call("accounts.create", name="Euro bank", type="BANK", currency="EUR")
    body = {"date": "2026-01-05", "currency": "USD", "splits": [
        {"account_id": euro["id"], "value": "110.00", "amount": "100.00"},
        {"account_id": accounts[CHECKING], "value": "-110.00"}]}
    made = call("transactions.create", **body)
    assert (made["currency"], made["splits"][0]["value"], made["splits"][0]["amount"]) == (
        "USD", "110.00", "100.00")
    assert call("accounts.get", id=euro["id"])["balance"] == "100.00"
    del body["splits"][0]["amount"]
    refused(call, "invalid", "transactions.create", "splits.0.amount", **body)
    body["splits"][0]["amount"] = "-100.00"
    refused(call, "invalid", "transactions.create", "splits.0.amount", **body)


def test_search(call, made):
    accounts = ids(call)
    second = call("transactions.create", **purchase(
        accounts, date="2026-03-09", description="Café", num="A-77", notes="Kept Receipt"))
    second = edit(call, second, splits=[second["splits"][0] | {"memo": "blue ink"},
                                        *second["splits"][1:]])

    def find(**filters):
        found = call("transactions.list", **filters)["items"]
        assert len({t["id"] for t in found}) == len(found)
        return [t["id"] for t in found]
    both, one, two = [second["id"], made["id"]], [made["id"]], [second["id"]]
    assert find()[:2] == both
    assert find(text="office THINGS") == one
    for text in ("café", "a-77", "receipt", "BLUE"):
        assert find(text=text) == two, text
    assert find(text="no such words") == []
    assert find(text="100%") == [] and find(text="'; --") == [] and find(text="caf.") == []
    assert find(date_from="2026-03-05", date_to="2026-03-09") == both
    assert find(date_from="2026-03-06") == two
    assert find(date_from="2026-01-01", date_to="2026-03-08") == one
    assert find(amount_min="40", amount_max="40.00", date_from="2026-01-01") == both
    assert find(amount_min="100.01", date_from="2026-01-01") == []
    assert find(amount_max="39.99", date_from="2026-01-01") == []
    assert find(account_id=accounts["Expenses:Cable"]) == both
    assert find(account_id=accounts["Expenses:Cable"], amount_min="50") == []
    assert find(account_id=accounts["Expenses:Cable"], text="café", date_from="2026-03-09",
                amount_min="40") == two

    page = call("transactions.list", limit=1)
    seen = [page["items"][0]["id"]]
    while page["next_cursor"]:
        page = call("transactions.list", limit=1, cursor=page["next_cursor"])
        seen += [t["id"] for t in page["items"]]
    assert seen == find()


def test_scheduled_patterns_are_hidden(call, made):
    """The engine keeps the pattern of a scheduled transaction as an ordinary-looking one."""
    book = call.book
    find_root = native._declare("gnc_book_get_template_root", ctypes.c_void_p, ctypes.c_void_p)
    root = find_root(native.pointer(book.qof))
    before = everything(call)
    account = gnucash.Account(book.qof)
    account.SetName("pattern")
    account.SetType(gnucash.ACCT_TYPE_BANK)
    account.SetCommodity(book.currency("USD"))
    native._declare("gnc_account_append_child", None, ctypes.c_void_p, ctypes.c_void_p)(
        root, native.pointer(account))
    pattern = book.transaction(made["id"]).Clone()
    pattern.BeginEdit()
    for split in pattern.GetSplitList():
        split.SetAccount(account)
    pattern.CommitEdit()
    assert everything(call) == before
    refused(call, "not_found", "transactions.get", id=pattern.GetGUID().to_string())
    refused(call, "not_found", "accounts.get", id=account.GetGUID().to_string())


def test_invoice_transactions_are_protected(call):
    from gnucash import GncNumeric
    from gnucash.gnucash_business import Customer, Entry, Invoice
    import datetime
    accounts, book = ids(call), call.book
    owed = call("accounts.create", name="Owed", type="RECEIVABLE")
    dollars = book.currency("USD")
    invoice = Invoice(book.qof, "1", dollars, Customer(book.qof, "1", dollars, "Example"))
    entry = Entry(book.qof, invoice, datetime.date(2026, 1, 1))
    entry.SetQuantity(GncNumeric(1))
    entry.SetInvAccount(book.account(accounts["Income:Other Income"]))
    entry.SetInvPrice(GncNumeric(10))
    day = datetime.date(2026, 1, 1)
    invoice.PostToAccount(book.account(owed["id"]), day, day, "", True, False)
    posted = call("transactions.list", account_id=owed["id"])["items"][0]
    assert posted["read_only_reason"]
    key = {"id": posted["id"], "version": posted["version"]}
    refused(call, "conflict", "transactions.update", num="1", **key)
    refused(call, "conflict", "transactions.delete", **key)
    refused(call, "conflict", "transactions.void", reason="x", **key)

    # A payment is not marked read-only by the engine, but its lot ties it to the invoice.
    invoice.GetOwner().ApplyPayment(None, [], book.account(owed["id"]),
                                    book.account(accounts[CHECKING]), GncNumeric(10),
                                    GncNumeric(1), day, "", "", False)
    paid = next(t for t in call("transactions.list", account_id=owed["id"])["items"]
                if t["id"] != posted["id"])
    assert paid["read_only_reason"] is None
    key = {"id": paid["id"], "version": paid["version"]}
    refused(call, "conflict", "transactions.update", num="1", **key)
    refused(call, "conflict", "transactions.delete", **key)
    refused(call, "conflict", "transactions.void", reason="x", **key)


def test_editing_after_an_account_was_closed_to_new_entries(call, made):
    """Splits already in a placeholder may stay and be edited, but no more may be added."""
    accounts = ids(call)
    books = call("accounts.get", id=accounts["Expenses:Books"])
    call("accounts.update", id=books["id"], version=books["version"], placeholder=True)
    first, second, third = made["splits"]
    edited = edit(call, made, splits=[first | {"value": "61.00", "amount": None},
                                      second | {"value": "39.00", "amount": None}, third])
    assert balances(call)["Expenses:Books"] == "61.00"
    first, second, third = edited["splits"]
    refused(call, "invalid", "transactions.update", "splits.1.account_id", id=made["id"],
            version=edited["version"], splits=[first, second | {"account_id": books["id"]}, third])


def test_a_split_cannot_be_listed_twice(call, made):
    first, second, third = made["splits"]
    refused(call, "invalid", "transactions.update", "splits.1.id", id=made["id"],
            version=made["version"], splits=[first, first | {"value": "40.00", "amount": None}, third])


def test_too_many_splits(call):
    split = {"account_id": ids(call)[CHECKING], "value": "0"}
    refused(call, "invalid", "transactions.create", "splits", date="2026-01-01",
            splits=[split] * 1001)


def close_period(book, days):
    """What the desktop program's book options do for "Day Threshold for Read-Only"."""
    qof, ptr = native.pointer(book.qof), ctypes.c_void_p
    native._declare("qof_book_begin_edit", None, ptr)(qof)
    # Variable arguments, so other types than in ops_setup.py: that needs a library of its own.
    native._declare("qof_instance_set", None, ptr, ctypes.c_char_p, ctypes.c_double, ptr,
                    library=ctypes.CDLL("libgnc-engine.so"))(
        qof, b"autoreadonly-days", days, None)
    native._declare("qof_book_commit_edit", None, ptr)(qof)


def set_closed(call, date):
    return call("book.update_settings", version=call("book.settings")["version"],
                closed_through=date)


@pytest.mark.parametrize("how", ["date", "days"])
def test_closed_period(call, how):
    accounts, book = ids(call), call.book
    today = datetime.date.today()
    first = today - datetime.timedelta(30)
    before = str(first - datetime.timedelta(1))

    def enter(date):
        return call("transactions.create", **purchase(accounts, date=str(date)))
    old, void, edge = enter(before), enter(before), enter(first)
    void = call("transactions.void", id=void["id"], version=void["version"], reason="x")
    empty = call("accounts.create", name="Late", type="BANK")
    if how == "date":
        assert set_closed(call, before)["closed_through"] == before
    else:
        close_period(book, 30)

    key = {"id": old["id"], "version": old["version"]}
    refused(call, "conflict", "transactions.update", num="1", **key)
    refused(call, "conflict", "transactions.update", "date", date=before,
            id=edge["id"], version=edge["version"])
    refused(call, "conflict", "transactions.delete", **key)
    refused(call, "conflict", "transactions.void", reason="x", **key)
    refused(call, "conflict", "transactions.unvoid", id=void["id"], version=void["version"])
    refused(call, "conflict", "transactions.create", "date", **purchase(accounts, date=before))
    refused(call, "conflict", "setup.opening_balances", "date", date=before,
            balances=[{"account_id": empty["id"], "amount": "5"}])

    # The first open day is open, and so is everything once the rule is off again.
    edge = call("transactions.update", id=edge["id"], version=edge["version"], num="1")
    enter(first)
    if how == "date":
        assert set_closed(call, None)["closed_through"] is None
    else:
        close_period(book, 0)
    call("transactions.update", num="1", **key)
    call("transactions.update", id=edge["id"], version=edge["version"], date=before)


def test_the_later_limit_counts(call):
    today = datetime.date.today()
    day = [str(today - datetime.timedelta(n)) for n in range(40)]
    accounts = ids(call)
    close_period(call.book, 30)
    for ours, first_open in ((35, 30), (10, 9)):
        set_closed(call, day[ours])
        refused(call, "conflict", "transactions.create", "date",
                **purchase(accounts, date=day[first_open + 1]))
        call("transactions.create", **purchase(accounts, date=day[first_open]))


def test_closing_dates_that_are_refused(call):
    version = call("book.settings")["version"]
    tomorrow = str(datetime.date.today() + datetime.timedelta(1))
    for bad in (tomorrow, "2026-02-30", "", 5):
        refused(call, "invalid", "book.update_settings", "closed_through", version=version,
                closed_through=bad)
    assert call("book.settings")["version"] == version


@pytest.mark.parametrize("how", ["date", "days"])
def test_closed_period_is_kept_in_the_book(sample, how):
    with Book.open(sample) as book:
        call = Direct(book)
        old = call("transactions.create", **purchase(ids(call), date="2020-01-01"))
        if how == "date":
            set_closed(call, "2020-12-31")
        else:
            with book.atomic():
                close_period(book, 30)
    with Book.open(sample) as book:
        refused(Direct(book), "conflict", "transactions.delete", id=old["id"],
                version=old["version"])
