"""The figures on the first page, all worked out by the engine."""
import datetime
import time

from gnucash import GncNumeric, gnucash_core_c as c

from . import native_business as nb
from .book import commodity_name
from .business import (CUSTOMER, VENDOR, document_side, due_day, find_all, is_posted,
                       lot_balance, lot_document, lots_of, money, owner_accounts, remaining)
from .ops_setup import _fiscal_year_start
from .ops_transactions import list_transactions
from .registry import op

CASH = {c.ACCT_TYPE_BANK, c.ACCT_TYPE_CASH}
RECENT = 15


def _today():
    return datetime.date.today()


def _midnight(day):
    return int(time.mktime((day.year, day.month, day.day, 0, 0, 0, 0, 0, -1)))


def _total(book, amounts, now):
    """Add up (engine number, commodity) in the book's currency, at the latest prices up to
    now. None if there is no price for one of them: a total without it would be wrong."""
    main, total = book.default_currency(), 0
    for amount, commodity in amounts:
        converted = nb.exact(c.xaccAccountConvertBalanceToCurrencyAsOfDate(
            book.root.instance, getattr(amount, "instance", amount),
            getattr(commodity, "instance", commodity), main.instance, now))
        if not converted and nb.exact(amount):
            return None  # the engine answers zero when it has no price
        total += converted
    return total


def _credit(book, side):
    """Payments and credit notes not used yet, as (engine number, commodity). What is owed on
    documents, less this, is the balance of the receivable or payable accounts."""
    found = []
    for account in owner_accounts(book, side):
        for lot in lots_of(account):
            owner, document = nb.lot_owner(lot), lot_document(lot)
            if owner is None or owner[0] != side.owner_type or (
                    document is not None and not c.gncInvoiceGetIsCreditNote(document)):
                continue
            left = -side.sign * lot_balance(lot)
            if left:
                found.append((GncNumeric(left.numerator, left.denominator),
                              account.GetCommodity()))
    return found


def _text(value, book):
    return None if value is None else money(value, book.default_currency().get_fraction())


def _period(book, accounts, start, today, now):
    """Income and expense from `start` to today, without year-end closing entries."""
    def change(kind):
        return _total(book, [
            (a.GetNoclosingBalanceChangeForPeriod(_midnight(start), now, False),
             a.GetCommodity()) for a in accounts if a.GetType() == kind], now)

    income, expense = change(c.ACCT_TYPE_INCOME), change(c.ACCT_TYPE_EXPENSE)
    income = None if income is None else -income  # the engine keeps income negative
    net = None if None in (income, expense) else income - expense
    return {"date_from": start.isoformat(), "date_to": today.isoformat(),
            "income": _text(income, book), "expense": _text(expense, book),
            "net": _text(net, book)}


@op("dashboard.get", write=False)
def get(book):
    today = _today()
    now = _midnight(today + datetime.timedelta(1))
    accounts = book.root.get_descendants()
    owed = {(side, late): [] for side in (CUSTOMER, VENDOR) for late in (False, True)}
    for document in find_all(book, "gncInvoice"):
        side = document_side(document)
        if side is None or not is_posted(document) or c.gncInvoiceGetIsCreditNote(document):
            continue
        left = remaining(document, side)
        if left:
            entry = (GncNumeric(left.numerator, left.denominator),
                     c.gncInvoiceGetCurrency(document))
            owed[side, False].append(entry)
            if due_day(document) < today:
                owed[side, True].append(entry)
    month, day = map(int, _fiscal_year_start(book).split("-"))
    year = datetime.date(today.year, month, day)
    if year > today:
        year = year.replace(year=today.year - 1)

    def owed_text(side, late):
        return _text(_total(book, owed[side, late], now), book)

    return {
        "currency": commodity_name(book.default_currency()),
        "cash": _text(_total(book, [(a.GetBalance(), a.GetCommodity()) for a in accounts
                                    if a.GetType() in CASH], now), book),
        "receivables": owed_text(CUSTOMER, False),
        "receivables_overdue": owed_text(CUSTOMER, True),
        "customer_credit": _text(_total(book, _credit(book, CUSTOMER), now), book),
        "payables": owed_text(VENDOR, False),
        "payables_overdue": owed_text(VENDOR, True),
        "vendor_credit": _text(_total(book, _credit(book, VENDOR), now), book),
        "month": _period(book, accounts, today.replace(day=1), today, now),
        "fiscal_year": _period(book, accounts, year, today, now),
        "recent": list_transactions(book, limit=RECENT)["items"],
    }
