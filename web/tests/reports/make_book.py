"""Write a small synthetic business book, and the engine's own figures for it.

    python make_book.py BOOK.gnucash FACTS.json

Run with GnuCash's Python bindings on the path. Everything is dated so that results do not
depend on the day the tests run. Names and descriptions carry HTML on purpose.
"""

import ctypes
import json
import sys
from datetime import date, datetime

import gnucash.gnucash_core_c as core
from gnucash import Account, GncNumeric, GncPrice, Session, SessionOpenMode, Split, Transaction
from gnucash.gnucash_business import Bill, Customer, Entry, Invoice, Vendor
from gnucash.gnucash_core import GncCommodity

HOSTILE_ACCOUNT = "Savings <script>alert('acct')</script>"
HOSTILE_TEXT = "Refund <script>alert(\"desc\")</script> & <img src=x onerror=alert(1)>"
HOSTILE_CUSTOMER = "Smith & Sons <script>alert(1)</script>"
HOSTILE_ENTRY = "Design work <script>alert(2)</script>"

lib = ctypes.CDLL("libgnc-engine.so")
lib.qof_instance_get_guid.restype = ctypes.c_void_p
lib.qof_instance_get_guid.argtypes = [ctypes.c_void_p]
lib.guid_to_string.restype = ctypes.c_char_p
lib.guid_to_string.argtypes = [ctypes.c_void_p]

path, facts_path = sys.argv[1:]
session = Session("sqlite3://" + path, SessionOpenMode.SESSION_NEW_STORE)
book = session.book
root = book.get_root_account()
table = book.get_table()
usd = table.lookup("CURRENCY", "USD")
shares = GncCommodity(book, "Example Corp", "NASDAQ", "EXMP", "", 1)
table.insert(shares)


def money(text):
    return GncNumeric(round(float(text) * 100), 100)


def guid(thing):
    return lib.guid_to_string(lib.qof_instance_get_guid(int(thing.instance))).decode()


accounts = {}


def account(key, name, kind, parent=None, commodity=usd, placeholder=False):
    new = Account(book)
    new.BeginEdit()
    new.SetName(name)
    new.SetType(kind)
    new.SetCommodity(commodity)
    new.SetPlaceholder(placeholder)
    (accounts[parent] if parent else root).append_child(new)
    new.CommitEdit()
    accounts[key] = new


account("assets", "Assets", core.ACCT_TYPE_ASSET, placeholder=True)
account("checking", "Checking", core.ACCT_TYPE_BANK, "assets")
account("savings", HOSTILE_ACCOUNT, core.ACCT_TYPE_BANK, "assets")
account("receivable", "Accounts receivable", core.ACCT_TYPE_RECEIVABLE, "assets")
account("stock", "Example Corp", core.ACCT_TYPE_STOCK, "assets", shares)
account("liabilities", "Liabilities", core.ACCT_TYPE_LIABILITY, placeholder=True)
account("card", "Credit card", core.ACCT_TYPE_CREDIT, "liabilities")
account("payable", "Accounts payable", core.ACCT_TYPE_PAYABLE, "liabilities")
account("equity", "Equity", core.ACCT_TYPE_EQUITY, placeholder=True)
account("opening", "Opening balances", core.ACCT_TYPE_EQUITY, "equity")
account("draws", "Owner draws", core.ACCT_TYPE_EQUITY, "equity")
account("income", "Income", core.ACCT_TYPE_INCOME, placeholder=True)
account("sales", "Sales", core.ACCT_TYPE_INCOME, "income")
account("interest", "Interest", core.ACCT_TYPE_INCOME, "income")
account("expenses", "Expenses", core.ACCT_TYPE_EXPENSE, placeholder=True)
account("rent", "Rent", core.ACCT_TYPE_EXPENSE, "expenses")
account("supplies", "Supplies", core.ACCT_TYPE_EXPENSE, "expenses")


def post(day, text, debit, credit, amount, num="", quantity=None, reconciled=None, cleared=False):
    txn = Transaction(book)
    txn.BeginEdit()
    txn.SetCurrency(usd)
    txn.SetDate(day.day, day.month, day.year)
    txn.SetDescription(text)
    txn.SetNum(num)
    txn.SetNotes(f"Private note on {text}")
    for key, sign in ((debit, 1), (credit, -1)):
        value = money(amount) if sign > 0 else money(amount).neg()
        split = Split(book)
        split.SetParent(txn)
        split.SetAccount(accounts[key])
        split.SetValue(value)
        split.SetAmount(GncNumeric(quantity, 1) if quantity and sign > 0 else value)
        if reconciled and key == "checking":
            split.SetReconcile("y")
            split.SetDateReconciledSecs(datetime(reconciled.year, reconciled.month, reconciled.day, 12))
        elif cleared and key == "savings":
            split.SetReconcile("c")
    txn.CommitEdit()
    return guid(txn)


post(date(2024, 12, 31), "Opening balance", "checking", "opening", "10000.00", reconciled=date(2025, 1, 31))
post(date(2024, 12, 31), "Opening balance", "savings", "opening", "5000.00")
for month in range(1, 7):
    post(date(2025, month, 3), "Office rent", "rent", "checking", "1200.00", str(100 + month),
         reconciled=date(2025, month, 28) if month < 4 else None)
    post(date(2025, month, 15), "Counter sales", "checking", "sales", f"{2000 + 100 * month}.50")
post(date(2025, 2, 20), HOSTILE_TEXT, "supplies", "card", "45.67")
post(date(2025, 3, 31), "Interest", "savings", "interest", "12.34", cleared=True)
post(date(2025, 4, 10), "Buy shares", "stock", "savings", "500.00", quantity=10)
post(date(2025, 5, 5), "Draw", "draws", "checking", "750.00")

price = GncPrice(book)
price.begin_edit()
price.set_commodity(shares)
price.set_currency(usd)
price.set_time64(datetime(2025, 6, 30))
price.set_value(GncNumeric(60, 1))
price.set_typestr("last")
price.commit_edit()
book.get_price_db().add_price(price)

customer = Customer(book, "C1", usd, HOSTILE_CUSTOMER)
vendor = Vendor(book, "V1", usd, "Paper Supply Co")
for owner in (customer, vendor):
    owner.BeginEdit()
    owner.GetAddr().SetName("Accounts <b>dept</b>")
    owner.GetAddr().SetAddr1("1 Example Street")
    owner.CommitEdit()


def invoice(kind, number, owner, posted, due, to, lines):
    new = kind(book, number, usd, owner, posted)
    for text, quantity, unit_price, target in lines:
        entry = Entry(book, new, posted)
        entry.BeginEdit()
        entry.SetDescription(text)
        entry.SetQuantity(GncNumeric(quantity, 1))
        side = "Inv" if kind is Invoice else "Bill"
        getattr(entry, f"Set{side}Account")(accounts[target])
        getattr(entry, f"Set{side}Price")(money(unit_price))
        entry.CommitEdit()
    new.PostToAccount(accounts[to], posted, due, "Posted", True, False)
    return new


first = invoice(Invoice, "INV-001", customer, date(2025, 2, 10), date(2025, 3, 12), "receivable",
                [(HOSTILE_ENTRY, 3, "250.00", "sales"), ("Hosting", 1, "49.99", "sales")])
invoice(Invoice, "INV-002", customer, date(2025, 6, 20), date(2025, 7, 20), "receivable",
        [("Support", 2, "100.00", "sales")])
bill = invoice(Bill, "BILL-9", vendor, date(2025, 4, 1), date(2025, 5, 1), "payable",
               [("Paper", 10, "8.25", "supplies")])
customer.ApplyPayment(None, [], accounts["receivable"], accounts["checking"], money("300.00"),
                      GncNumeric(1, 1), datetime(2025, 3, 1), "Part payment", "P1", True)


# Budgets are not in the Python bindings, so use the library.
class Numeric(ctypes.Structure):
    _fields_ = [("num", ctypes.c_int64), ("denom", ctypes.c_int64)]


lib.gnc_budget_new.restype = ctypes.c_void_p
lib.gnc_budget_new.argtypes = [ctypes.c_void_p]
lib.gnc_budget_set_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
lib.gnc_budget_set_num_periods.argtypes = [ctypes.c_void_p, ctypes.c_uint]
lib.gnc_budget_set_recurrence.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
lib.gnc_budget_set_account_period_value.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, Numeric]


class GDate(ctypes.Structure):
    _fields_ = [("julian", ctypes.c_uint), ("packed", ctypes.c_uint)]


class Recurrence(ctypes.Structure):
    _fields_ = [("start", GDate), ("ptype", ctypes.c_int), ("mult", ctypes.c_uint16), ("wadj", ctypes.c_int)]


glib = ctypes.CDLL("libglib-2.0.so.0")
start = GDate()
glib.g_date_clear(ctypes.byref(start), 1)
glib.g_date_set_dmy(ctypes.byref(start), 1, 1, ctypes.c_uint16(2025))
recurrence = Recurrence()
lib.recurrenceSet.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
PERIOD_MONTH = 3
lib.recurrenceSet(ctypes.byref(recurrence), 1, PERIOD_MONTH, ctypes.byref(start), 0)
budget = lib.gnc_budget_new(int(book.instance))
lib.gnc_budget_set_name(budget, b"Plan <script>alert(3)</script>")
lib.gnc_budget_set_num_periods(budget, 6)
lib.gnc_budget_set_recurrence(budget, ctypes.byref(recurrence))
for period in range(6):
    lib.gnc_budget_set_account_period_value(budget, int(accounts["rent"].instance), period, Numeric(125000, 100))
    lib.gnc_budget_set_account_period_value(budget, int(accounts["sales"].instance), period, Numeric(-220000, 100))
budget_guid = lib.guid_to_string(lib.qof_instance_get_guid(budget)).decode()

session.save()


# Independent figures, straight from the engine's balances.
def balance(key, day):
    value = accounts[key].GetBalanceAsOfDate(datetime(day.year, day.month, day.day, 23, 59, 59))
    assert value.denom() in (1, 100)
    return value.num() * 100 // value.denom()  # cents, or hundredths of a share


facts = {
    "accounts": {key: guid(item) for key, item in accounts.items()},
    "balances": {
        str(day): {key: balance(key, day) for key in accounts}
        for day in (date(2024, 12, 31), date(2025, 3, 31), date(2025, 6, 30))
    },
    "customer": guid(customer),
    "vendor": guid(vendor),
    "invoice": guid(first),
    "bill": guid(bill),
    "budget": budget_guid,
    "hostile": [HOSTILE_ACCOUNT, HOSTILE_TEXT, HOSTILE_CUSTOMER, HOSTILE_ENTRY],
}
session.end()
with open(facts_path, "w") as out:
    json.dump(facts, out, indent=1)
