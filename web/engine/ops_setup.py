"""Setting up a new book: starter chart, opening balances and company settings."""
import ctypes
import datetime
import re

from gnucash import gnucash_core_c as c

from . import charts, native, ops_transactions
from .book import commodity_name
from .closing import CLOSED_THROUGH, check_open
from .errors import conflict, invalid
from .ops_accounts import BUSINESS, account_id, list_accounts
from .registry import op
from .values import (UNSET, check_version, content_version, format_amount, parse_amount,
                     parse_date, parse_text)

_ptr, _text = ctypes.c_void_p, ctypes.c_char_p
_app = ctypes.CDLL("libgnc-app-utils.so")  # already loaded by the bindings
_find_equity = native._declare("gnc_find_or_create_equity_account", _ptr, _ptr, ctypes.c_int,
                               _ptr, library=_app)
_mark_opening_feature = native._declare("gnc_set_use_equity_type_opening_balance_account", None,
                                        _ptr, library=_app)
_get_guid = native._declare("qof_instance_get_guid", _ptr, _ptr)
_get_option, _set_option = native._get_text, native._set_text
_begin_edit = native._declare("qof_book_begin_edit", None, _ptr)
_commit_edit = native._declare("qof_book_commit_edit", None, _ptr)
_new_date = native._declare("g_date_new_dmy", _ptr, ctypes.c_uint8, ctypes.c_int, ctypes.c_uint16)
_free_date = native._declare("g_date_free", None, _ptr)
_day = native._declare("g_date_get_day", ctypes.c_uint8, _ptr)
_month = native._declare("g_date_get_month", ctypes.c_int, _ptr)
# These two take name and value pairs ending in null, like g_object_set and g_object_get.
_set_property = native._declare("qof_instance_set", None, _ptr, _text, _ptr, _ptr)
_get_property = native._declare("qof_instance_get", None, _ptr, _text, ctypes.POINTER(_ptr), _ptr)

_OPENING = 0  # EQUITY_OPENING_BALANCE in gnc-ui-util.h

# Our names for the options that GnuCash's own reports and invoices read.
COMPANY = {"name": "Company Name", "address": "Company Address",
           "contact": "Company Contact Person", "phone": "Company Phone Number",
           "fax": "Company Fax Number", "email": "Company Email Address",
           "website": "Company Website URL", "tax_id": "Company ID"}
DEFAULT_NOTE = "gncweb-default-printed-note"  # ours, so GnuCash keeps it but does not show it


def default_printed_note(book):
    return native.get_book_text(book.qof, DEFAULT_NOTE)


@op("setup.charts", write=False)
def list_charts(book):
    return {"items": [chart for _, chart in charts.available().values()], "next_cursor": None}


@op("setup.apply_chart", write=True)
def apply_chart(book, *, chart, currency=None):
    """Fill an empty book with a starter chart. Returns the accounts."""
    found = charts.available().get(chart) if isinstance(chart, str) else None
    if found is None:
        raise invalid("Choose one of the starter charts.", "chart")
    commodity = book.default_currency() if currency is None else book.currency(currency)
    if book.root.get_descendants() or ops_transactions.list_transactions(book, limit=1)["items"]:
        raise conflict("This book already has accounts. "
                       "A starter chart can only go into an empty book.")
    _mark_opening_feature(native.pointer(book.qof))
    charts.copy_into(book, found[0], commodity)
    return list_accounts(book)


def _existing_opening_account(book, commodity):
    found = c.gnc_account_lookup_by_opening_balance(book.root.instance, commodity.instance)
    return book.find_account(c.guid_to_string(c.gncAccountGetGUID(found))) if found else None


def _check_opening_account(book, commodity):
    """The engine would also use an account it has not marked, going by its name."""
    marked = _existing_opening_account(book, commodity)
    for account in [marked] if marked else book.root.get_descendants():
        if account.GetPlaceholder() and (marked or (
                account.GetType() == c.ACCT_TYPE_EQUITY
                and account.GetName().startswith("Opening Balances")
                and commodity_name(account.GetCommodity()) == commodity_name(commodity))):
            raise conflict(f"{account.GetName()} only groups other accounts, so nothing can be "
                           "entered in it.")


def _opening_account(book, commodity):
    """The opening balances account for a currency, made by the engine if missing."""
    account = _existing_opening_account(book, commodity)
    if account is None:
        made = _find_equity(native.pointer(book.root), _OPENING, native.pointer(commodity))
        account = book.find_account(ctypes.string_at(_get_guid(made), 16).hex())
        account.SetIsOpeningBalance(True)
        # The engine adds the currency to the name unless it matches the machine's locale.
        # Leave it off for the book's own currency, wherever this runs.
        if (commodity_name(commodity) == commodity_name(book.default_currency())
                and not c.gnc_account_lookup_by_name(book.root.instance, "Opening Balances")):
            account.SetName("Opening Balances")
    return account


def _has_opening_balance(account):
    return any(other.GetAccount() and other.GetAccount().GetIsOpeningBalance()
               for split in account.GetSplitList()
               for other in split.GetParent().GetSplitList())


@op("setup.opening_balances", write=True)
def opening_balances(book, *, date, balances, request_id=None):
    """One transaction per account against Opening Balances. All are saved, or none.

    Amounts are in the account's currency with the engine's sign: money owed is negative.
    """
    day = parse_date(date)
    request = book.request_guid("setup.opening_balances", request_id)
    if not isinstance(balances, list) or not balances or len(balances) > 1000:
        raise invalid("Enter between 1 and 1000 balances.", "balances")
    entries, seen = [], set()
    for index, given in enumerate(balances):
        field = f"balances.{index}"
        if not isinstance(given, dict) or given.keys() != {"account_id", "amount"}:
            raise invalid("Each balance needs an account and an amount.", field)
        account = book.account(given["account_id"], f"{field}.account_id")
        guid, commodity = account_id(account), account.GetCommodity()
        if guid in seen:
            raise invalid("This account is listed twice.", f"{field}.account_id")
        seen.add(guid)
        if account.GetPlaceholder():
            raise invalid(f"{account.GetName()} only groups other accounts. "
                          "Choose one inside it.", f"{field}.account_id")
        if account.GetType() in BUSINESS:
            raise invalid("Enter each unpaid invoice or bill instead of one balance.",
                          f"{field}.account_id")
        if not commodity.is_currency():
            raise invalid("Enter shares and funds as a purchase, so that their cost is known.",
                          f"{field}.account_id")
        if (account.GetIsOpeningBalance() or account.GetType() == c.ACCT_TYPE_TRADING
                or account.GetType() == c.ACCT_TYPE_EQUITY
                and account.GetName().startswith("Opening Balances")):
            raise invalid("This account is worked out from the others.", f"{field}.account_id")
        amount = parse_amount(given["amount"], commodity.get_fraction(), f"{field}.amount")
        part = request and f"{request}:{guid}"
        done = part and book.find_transaction(book.request_guid("transactions.create", part))
        if not done:  # a repeat gets its first answer, even if the period was closed since
            check_open(book, day)
        if not done and _has_opening_balance(account):
            raise conflict("This account already has an opening balance. Edit that instead.",
                           f"{field}.account_id")
        _check_opening_account(book, commodity)
        if amount.num():
            entries.append((guid, commodity, amount, part))
    made = []
    for guid, commodity, amount, part in entries:
        value = format_amount(amount, commodity.get_fraction())
        against = format_amount(amount.neg(), commodity.get_fraction())
        made.append(ops_transactions.create(
            book, date=date, description="Opening balance", request_id=part,
            currency=commodity.get_mnemonic(), splits=[
                {"account_id": guid, "value": value},
                {"account_id": account_id(_opening_account(book, commodity)),
                 "value": against}]))
    return {"items": made, "next_cursor": None}


def _fiscal_year_start(book):
    end = _ptr()
    _get_property(native.pointer(book.qof), b"fy-end", ctypes.byref(end), None)
    if not end.value:
        return "01-01"
    last = datetime.date(2001, _month(end), min(_day(end), 28) if _month(end) == 2 else _day(end))
    _free_date(end)
    return f"{last + datetime.timedelta(1):%m-%d}"


@op("book.settings", write=False)
def settings(book):
    qof = native.pointer(book.qof)
    content = {"company": {key: (_get_option(qof, f"options/Business/{name}".encode())
                                 or b"").decode() for key, name in COMPANY.items()},
               "fiscal_year_start": _fiscal_year_start(book),
               "default_printed_note": default_printed_note(book),
               "closed_through": native.get_book_text(book.qof, CLOSED_THROUGH)
               or None}
    return content | {"version": content_version(content)}


@op("book.update_settings", write=True)
def update_settings(book, *, version, company=UNSET, fiscal_year_start=UNSET,
                    default_printed_note=UNSET, closed_through=UNSET):
    """Change only the fields supplied, inside `company` too. `closed_through` is the last
    day of the closed period, or None to open it all again."""
    check_version(version, settings(book)["version"])
    changes = {}
    if company is not UNSET:
        if not isinstance(company, dict) or company.keys() - COMPANY.keys():
            raise invalid("Unknown company field.", "company")
        changes = {key: parse_text(value, f"company.{key}") for key, value in company.items()}
    if default_printed_note is not UNSET:
        default_printed_note = parse_text(default_printed_note, "default_printed_note")
    if fiscal_year_start is not UNSET:
        # 2001 has no 29 February, which could not start a year every year.
        if (not isinstance(fiscal_year_start, str)
                or not re.fullmatch("[0-9]{2}-[0-9]{2}", fiscal_year_start)):
            raise invalid("Enter the first day of the year as MM-DD.", "fiscal_year_start")
        start = parse_date(f"2001-{fiscal_year_start}", "fiscal_year_start")
    if closed_through not in (UNSET, None):
        if parse_date(closed_through, "closed_through") > datetime.date.today():
            raise invalid("Choose today or an earlier date.", "closed_through")

    qof = native.pointer(book.qof)
    for key, value in changes.items():
        _set_option(qof, f"options/Business/{COMPANY[key]}".encode(), value.encode())
    if default_printed_note is not UNSET:
        native.set_book_text(book.qof, DEFAULT_NOTE, default_printed_note)
    if fiscal_year_start is not UNSET:
        last = start + datetime.timedelta(364)
        end = _new_date(last.day, last.month, last.year)
        _begin_edit(qof)
        _set_property(qof, b"fy-end", end, None)
        _commit_edit(qof)
        _free_date(end)
    if closed_through is not UNSET:
        native.set_book_text(book.qof, CLOSED_THROUGH, closed_through or "")
    return settings(book)
