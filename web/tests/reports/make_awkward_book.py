"""Write a synthetic book full of awkward cases, and its figures worked out by hand.

    python make_awkward_book.py BOOK.gnucash FACTS.json

The business year ends on 30 June and is closed. The figures in `balances` come from the
ledger kept here in Python; the script stops if the engine disagrees with it.
"""

import ctypes
import json
import sys
from collections import defaultdict
from datetime import date, datetime

import gnucash.gnucash_core_c as core
from gnucash import Account, GncNumeric, GncPrice, Session, SessionOpenMode, Split, Transaction
from gnucash.gnucash_business import (
    Bill, Customer, Entry, Invoice, TaxTable, TaxTableEntry, Vendor, GNC_AMT_TYPE_PERCENT,
)

LONG = "Long name " + "x" * 1500
NAMES = {
    "sales": "Sales \"net\" & 'other' {x} #{y}# ;,\\ 100%",
    "euro": "Ünïcode 日本語 🎉 €",
    "rent": "disabled",
    "travel": "&amp; &lt;b&gt; already escaped",
    "supplies": LONG,
    "tax": "#t",
    "retained": "all",
}

lib = ctypes.CDLL("libgnc-engine.so")
lib.qof_instance_get_guid.restype = ctypes.c_void_p
lib.qof_instance_get_guid.argtypes = [ctypes.c_void_p]
lib.guid_to_string.restype = ctypes.c_char_p
lib.guid_to_string.argtypes = [ctypes.c_void_p]

path, facts_path = sys.argv[1:]
session = Session("sqlite3://" + path, SessionOpenMode.SESSION_NEW_STORE)
book = session.book
root = book.get_root_account()
usd = book.get_table().lookup("CURRENCY", "USD")
eur = book.get_table().lookup("CURRENCY", "EUR")
accounts, ledger = {}, defaultdict(list)


def guid(thing):
    return lib.guid_to_string(lib.qof_instance_get_guid(int(thing.instance))).decode()


def money(cents):
    return GncNumeric(cents, 100)


def account(key, kind, parent=None, currency=usd):
    new = Account(book)
    new.BeginEdit()
    new.SetName(NAMES.get(key, key.capitalize()))
    new.SetType(kind)
    new.SetCommodity(currency)
    (accounts[parent] if parent else root).append_child(new)
    new.CommitEdit()
    accounts[key] = new


account("assets", core.ACCT_TYPE_ASSET)
account("checking", core.ACCT_TYPE_BANK, "assets")
account("euro", core.ACCT_TYPE_BANK, "assets", eur)
account("receivable", core.ACCT_TYPE_RECEIVABLE, "assets")
account("liabilities", core.ACCT_TYPE_LIABILITY)
account("payable", core.ACCT_TYPE_PAYABLE, "liabilities")
account("tax", core.ACCT_TYPE_LIABILITY, "liabilities")
account("equity", core.ACCT_TYPE_EQUITY)
account("opening", core.ACCT_TYPE_EQUITY, "equity")
account("retained", core.ACCT_TYPE_EQUITY, "equity")
account("income", core.ACCT_TYPE_INCOME)
account("sales", core.ACCT_TYPE_INCOME, "income")
account("expenses", core.ACCT_TYPE_EXPENSE)
account("rent", core.ACCT_TYPE_EXPENSE, "expenses")
account("supplies", core.ACCT_TYPE_EXPENSE, "expenses")
account("travel", core.ACCT_TYPE_EXPENSE, "expenses", eur)


def post(day, text, lines, currency=usd, closing=False, void=False):
    """lines: (account, value in cents[, amount in cents of the account's currency])"""
    txn = Transaction(book)
    txn.BeginEdit()
    txn.SetCurrency(currency)
    txn.SetDate(day.day, day.month, day.year)
    txn.SetDescription(text)
    for key, value, *amount in lines:
        split = Split(book)
        split.SetParent(txn)
        split.SetAccount(accounts[key])
        split.SetValue(money(value))
        split.SetAmount(money(amount[0] if amount else value))
        if not void:
            ledger[key].append((str(day), amount[0] if amount else value, closing))
    if closing:
        txn.SetIsClosingTxn(True)
    txn.CommitEdit()
    if void:
        txn.Void("Entered twice & <wrong>")


post(date(2024, 6, 30), "Opening", [("checking", 2000000), ("euro", 105000, 100000), ("opening", -2105000)])
post(date(2024, 8, 10), "Sale", [("checking", 50000), ("sales", -50000)])
post(date(2024, 9, 5), "Rent", [("rent", 30000), ("checking", -30000)])
post(date(2024, 10, 1), "Train", [("travel", 10000), ("euro", -10000)], currency=eur)
post(date(2025, 1, 15), "Voided", [("supplies", 99999), ("checking", -99999)], void=True)
post(date(2025, 2, 3), "Pens; {a} 'b' \"c\" &amp; d", [("supplies", 1234), ("checking", -1234)])

for day, rate in ((datetime(2024, 6, 30), 105), (datetime(2024, 12, 31), 104), (datetime(2025, 6, 30), 120)):
    price = GncPrice(book)
    price.begin_edit()
    price.set_commodity(eur)
    price.set_currency(usd)
    price.set_time64(day)
    price.set_value(GncNumeric(rate, 100))
    price.set_typestr("last")
    price.commit_edit()
    book.get_price_db().add_price(price)

tax_table = TaxTable(book, "Ten & <percent>", TaxTableEntry(accounts["tax"], GNC_AMT_TYPE_PERCENT, GncNumeric(10, 1)))
owners = {}


def owner(kind, key, name):
    new = kind(book, key, usd, name)
    owners[key] = new


owner(Customer, "obrien", "O'Brien")
owner(Customer, "oakley", "Oakley")
owner(Customer, "smith_sons", "Smith & Sons")
owner(Customer, "smith_brothers", "Smith Brothers")
owner(Customer, "early", "Early \"payer\"")
owner(Customer, "gone", "Gone away")
owner(Vendor, "paper", "Paper <Supply> \"Co\"")
owner(Vendor, "all", "all")


def document(kind, number, who, posted, due, cents, taxed=False, credit=False):
    new = kind(book, number, usd, owners[who], posted)
    if credit:
        new.SetIsCreditNote(True)
    customer = kind is Invoice
    entry = Entry(book, new, posted)
    entry.BeginEdit()
    entry.SetDescription("Work & \"parts\"")
    entry.SetQuantity(GncNumeric(-1 if credit else 1, 1))
    side = "Inv" if customer else "Bill"
    target, control = ("sales", "receivable") if customer else ("supplies", "payable")
    getattr(entry, f"Set{side}Account")(accounts[target])
    getattr(entry, f"Set{side}Price")(money(cents))
    getattr(entry, f"Set{side}Taxable")(taxed)
    getattr(entry, f"Set{side}TaxIncluded")(False)
    if taxed:
        getattr(entry, f"Set{side}TaxTable")(tax_table)
    entry.CommitEdit()
    new.PostToAccount(accounts[control], posted, due, "Posted", True, False)
    sign = (1 if customer else -1) * (-1 if credit else 1)
    tax = cents // 10 if taxed else 0
    ledger[control].append((str(posted), sign * (cents + tax), False))
    ledger[target].append((str(posted), -sign * cents, False))
    ledger["tax"].append((str(posted), -sign * tax, False))
    return new


def pay(who, control, day, cents):
    sign = 1 if control == "receivable" else -1
    apply = getattr(owners[who], "ApplyPayment" if sign > 0 else "ApplyPaymentSecs")
    apply(None, [], accounts[control], accounts["checking"], money(sign * cents),
          GncNumeric(1, 1), datetime(day.year, day.month, day.day), "Paid", "", True)
    ledger["checking"].append((str(day), sign * cents, False))
    ledger[control].append((str(day), -sign * cents, False))


taxed_invoice = document(Invoice, "I1", "obrien", date(2024, 12, 1), date(2024, 12, 31), 20000, taxed=True)
pay("obrien", "receivable", date(2025, 2, 1), 12000)
document(Invoice, "I2", "oakley", date(2025, 5, 20), date(2025, 6, 10), 8000)
credit_note = document(Invoice, "C1", "oakley", date(2025, 6, 15), date(2025, 6, 15), 3000, credit=True)
document(Invoice, "I3", "smith_sons", date(2025, 4, 1), date(2025, 5, 1), 5000)
document(Invoice, "I4", "smith_brothers", date(2025, 6, 25), date(2025, 7, 25), 7000)
pay("early", "receivable", date(2025, 6, 1), 2500)
document(Invoice, "I5", "gone", date(2025, 2, 1), date(2025, 3, 1), 4000)
owners["gone"].BeginEdit()
owners["gone"].SetActive(False)
owners["gone"].CommitEdit()
taxed_bill = document(Bill, "B1", "paper", date(2025, 3, 1), date(2025, 4, 15), 9000, taxed=True)
document(Bill, "B2", "all", date(2025, 6, 1), date(2025, 7, 1), 4500)
pay("all", "payable", date(2025, 6, 20), 1500)

income = -sum(amount for _, amount, _ in ledger["sales"])
rent = sum(amount for _, amount, _ in ledger["rent"])
supplies = sum(amount for _, amount, _ in ledger["supplies"])
post(date(2025, 6, 30), "Closing Entries", [("sales", income), ("retained", -income)], closing=True)
post(date(2025, 6, 30), "Closing Entries",
     [("rent", -rent), ("supplies", -supplies), ("retained", rent + supplies)], closing=True)
# After the year end.
pay("oakley", "receivable", date(2025, 7, 10), 5000)

# The last day of the business year, as the desktop's book options store it.
lib.g_date_new_dmy.restype = ctypes.c_void_p
fy_end = ctypes.c_void_p(lib.g_date_new_dmy(30, 6, 2001))
qof = ctypes.c_void_p(int(book.instance))
lib.qof_book_begin_edit(qof)
lib.qof_instance_set(qof, b"fy-end", fy_end, None)
lib.qof_book_commit_edit(qof)
session.save()

DAYS = ("2024-06-30", "2024-12-31", "2025-06-30", "2025-07-31")


def balance(key, day, closing=True):
    return sum(amount for when, amount, closes in ledger[key] if when <= day and (closing or not closes))


for day in DAYS:
    for key, item in accounts.items():
        engine = item.GetBalanceAsOfDate(datetime.fromisoformat(day + "T23:59:59"))
        assert engine.num() * 100 == balance(key, day) * engine.denom(), (day, key, str(engine), balance(key, day))

facts = {
    "names": {key: item.GetName() for key, item in accounts.items()},
    "accounts": {key: guid(item) for key, item in accounts.items()},
    "balances": {day: {key: balance(key, day) for key in accounts} for day in DAYS},
    "before_closing": {day: {key: balance(key, day, False) for key in accounts} for day in DAYS},
    "owners": {key: guid(item) for key, item in owners.items()},
    "invoices": {"taxed": guid(taxed_invoice), "credit": guid(credit_note), "bill": guid(taxed_bill)},
}
session.end()
with open(facts_path, "w") as out:
    json.dump(facts, out, indent=1)
