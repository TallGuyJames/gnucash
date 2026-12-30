import ctypes

import gnucash
import pytest

from web.engine import native
from web.engine.book import Book
from web.engine.errors import OpError

from .conftest import Direct, everything, ids, purchase


def refused(call, error_code, op, error_field=None, /, **args):
    """The request fails with this error and changes nothing at all."""
    before = everything(call)
    with pytest.raises(OpError) as error:
        call(op, **args)
    assert (error.value.code, error.value.field) == (error_code, error_field), error.value
    assert everything(call) == before


def make(call, name="New", type="EXPENSE", **more):
    return call("accounts.create", name=name, type=type, **more)


def test_create(call):
    parent = ids(call)["Expenses"]
    made = make(call, " Paper ", parent_id=parent, code="610", description="Ünï",
                placeholder=True, hidden=True)
    assert made == call("accounts.get", id=made["id"])
    assert {k: made[k] for k in made if k not in ("id", "version")} == {
        "name": "Paper", "full_name": "Expenses:Paper", "code": "610", "description": "Ünï",
        "type": "EXPENSE", "parent_id": parent, "currency": "USD", "placeholder": True,
        "hidden": True, "balance": "0.00", "reconciled_balance": "0.00",
        "total_balance": "0.00"}


def test_create_repeated(call):
    first = make(call, request_id="1")
    assert make(call, request_id="1") == first


@pytest.mark.parametrize("args, code, field", [
    ({"name": ""}, "invalid", "name"), ({"name": "a:b"}, "invalid", "name"),
    ({"name": "Expenses"}, "conflict", "name"), ({"type": "ROOT"}, "invalid", "type"),
    ({"type": "nonsense"}, "invalid", "type"), ({"type": None}, "invalid", "type"),
    ({"parent_id": "0" * 32}, "invalid", "parent_id"),
    ({"currency": "ZZZ"}, "invalid", "currency"), ({"type": "STOCK"}, "invalid", "currency"),
    ({"hidden": "no"}, "invalid", "hidden"), ({"code": 5}, "invalid", "code")])
def test_create_refused(call, args, code, field):
    refused(call, code, "accounts.create", field, **{"name": "New", "type": "EXPENSE"} | args)


def test_type_must_fit_parent(call):
    refused(call, "invalid", "accounts.create", "parent_id", name="New", type="BANK",
            parent_id=ids(call)["Expenses"])


def test_edit_and_move(call):
    accounts = ids(call)
    account = call("accounts.get", id=accounts["Expenses:Books"])
    call("transactions.create", **purchase(accounts))
    # Posting to the account does not make this edit stale.
    edited = call("accounts.update", id=account["id"], version=account["version"],
                  name="Reading", parent_id=accounts["Expenses:Education"], hidden=True)
    assert edited["full_name"] == "Expenses:Education:Reading"
    assert (edited["balance"], edited["hidden"]) == ("60.00", True)
    assert edited["description"] == account["description"]
    refused(call, "stale", "accounts.update", "version", id=account["id"],
            version=account["version"], name="Other")
    top = call("accounts.update", id=account["id"], version=edited["version"], parent_id=None)
    assert (top["parent_id"], top["full_name"]) == (None, "Reading")


def test_edit_refused(call):
    accounts = ids(call)
    call("transactions.create", **purchase(accounts))

    def attempt(full_name, code, field, **change):
        account = call("accounts.get", id=accounts[full_name])
        refused(call, code, "accounts.update", field, id=account["id"],
                version=account["version"], **change)
    attempt("Expenses", "invalid", "parent_id", parent_id=accounts["Expenses:Taxes:Federal"])
    attempt("Expenses", "invalid", "parent_id", parent_id=accounts["Expenses"])
    attempt("Expenses", "invalid", "type", type="BANK")
    attempt("Expenses:Books", "conflict", "name", name="Cable")
    attempt("Expenses:Books", "conflict", "currency", currency="EUR")
    attempt("Expenses:Taxes:Federal", "conflict", "name", name="Medicare")
    attempt("Expenses:Books", "invalid", "parent_id", parent_id=accounts["Assets"])


def test_change_currency_of_an_unused_account(call):
    made = make(call, "Bank", "BANK")
    changed = call("accounts.update", id=made["id"], version=made["version"], currency="JPY")
    assert (changed["currency"], changed["balance"]) == ("JPY", "0")


def test_delete(call):
    made = make(call)
    refused(call, "stale", "accounts.delete", "version", id=made["id"], version="old")
    call("accounts.delete", id=made["id"], version=made["version"])
    refused(call, "not_found", "accounts.get", id=made["id"])


def test_delete_only_when_empty(call):
    accounts = ids(call)
    call("transactions.create", **purchase(accounts))
    for name in ("Expenses", "Expenses:Books"):
        account = call("accounts.get", id=accounts[name])
        refused(call, "conflict", "accounts.delete", id=account["id"],
                version=account["version"])


def test_delete_refused_while_a_tax_table_uses_it(call):
    made = make(call, "Sales tax", "LIABILITY")
    account = call.book.account(made["id"])
    from gnucash.gnucash_business import TaxTable, TaxTableEntry
    TaxTable(call.book.qof, "Tax", TaxTableEntry(account, True, gnucash.GncNumeric(8, 1)))
    assert native.account_is_referenced(call.book.qof, account)
    refused(call, "conflict", "accounts.delete", id=made["id"], version=made["version"])


def test_register(call):
    accounts = ids(call)
    checking = accounts["Assets:Current Assets:Checking Account"]
    for day in range(1, 8):
        call("transactions.create", **purchase(accounts, date=f"2026-03-{day:02d}"))
    balance = call("accounts.get", id=checking)["balance"]
    whole = call("accounts.register", account_id=checking)
    rows = whole["items"]
    assert whole["next_cursor"] is None and rows[0]["running_balance"] == balance
    assert rows[0]["transfer_label"] == "Split transaction"
    assert (rows[0]["amount"], rows[1]["running_balance"]) == (
        "-100.00", f"{float(balance) + 100:.2f}")
    assert [r["transaction"]["date"] for r in rows] == sorted(
        (r["transaction"]["date"] for r in rows), reverse=True)

    paged, cursor = [], None
    while True:
        page = call("accounts.register", account_id=checking, limit=2, cursor=cursor)
        paged += page["items"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
        assert len(page["items"]) == 2
    assert paged == rows
    assert call("accounts.register", account_id=checking, order="asc")["items"] == rows[::-1]
    some = call("accounts.register", account_id=checking, date_from="2026-03-02",
                date_to="2026-03-03")["items"]
    assert [r["transaction"]["date"] for r in some] == ["2026-03-03", "2026-03-02"]
    # The balance is that of the whole account, not of the rows shown.
    assert some == [r for r in rows if r["transaction"]["date"] in ("2026-03-02", "2026-03-03")]
    refused(call, "stale", "accounts.register", "cursor", account_id=checking, cursor="gone")
    refused(call, "invalid", "accounts.register", "limit", account_id=checking, limit=0)


def test_type_is_fixed_once_an_account_holds_transactions(call):
    accounts = ids(call)
    call("transactions.create", **purchase(accounts))
    account = call("accounts.get", id=accounts["Assets:Current Assets:Checking Account"])
    refused(call, "conflict", "accounts.update", "type", id=account["id"],
            version=account["version"], type="RECEIVABLE")
    changed = call("accounts.update", id=account["id"], version=account["version"], type="CASH")
    assert (changed["type"], changed["balance"]) == ("CASH", account["balance"])


def test_delete_refused_while_the_account_has_a_lot(call):
    made = make(call, "Lots", "ASSET")
    lot = gnucash.GncLot(call.book.qof)
    gnucash.gnucash_core_c.xaccAccountInsertLot(call.book.account(made["id"]).instance, lot.instance)
    refused(call, "conflict", "accounts.delete", id=made["id"], version=made["version"])


def test_delete_refused_while_a_scheduled_transaction_uses_it(sample):
    """Built with the engine's own functions, so it needs no operation for scheduling."""
    ptr, text = ctypes.c_void_p, ctypes.c_char_p

    def engine(name, result, *args):
        return native._declare(name, result, *args)
    with Book.open(sample) as book:
        used, unused = make(Direct(book), "Used"), make(Direct(book), "Unused")
        qof = native.pointer(book.qof)
        with book.atomic():
            scheduled = engine("xaccSchedXactionMalloc", ptr, ptr)(qof)
            engine("xaccSchedXactionSetName", None, ptr, text)(scheduled, b"Rent")
            pattern = gnucash.Transaction(book.qof)
            pattern.BeginEdit()
            pattern.SetCurrency(book.currency("USD"))
            split = gnucash.Split(book.qof)
            split.SetParent(pattern)
            template = ptr()
            engine("qof_instance_get", None, ptr, text, ctypes.POINTER(ptr), ptr)(
                scheduled, b"template-account", ctypes.byref(template), None)
            engine("xaccSplitSetAccount", None, ptr, ptr)(native.pointer(split), template)
            engine("qof_instance_set", None, ptr, text, ptr, ptr)(
                native.pointer(split), b"sx-account",
                engine("qof_instance_get_guid", ptr, ptr)(
                    native.pointer(book.account(used["id"]))), None)
            pattern.CommitEdit()
            engine("gnc_sxes_add_sx", None, ptr, ptr)(
                engine("gnc_book_get_schedxactions", ptr, ptr)(qof), scheduled)
            engine("gnc_sx_begin_edit", None, ptr)(scheduled)
            engine("gnc_sx_commit_edit", None, ptr)(scheduled)
    with Book.open(sample) as book:  # read back from the file
        call = Direct(book)
        refused(call, "conflict", "accounts.delete", id=used["id"], version=used["version"])
        call("accounts.delete", id=unused["id"], version=unused["version"])
