"""Billing terms and tax tables.

Posting a document gives it a private copy of both, so a change here reaches drafts and new
documents only. What is already posted keeps the terms and rates it was posted with.
"""
import gnucash
from gnucash import gnucash_core_c as c

from . import native, native_business as nb
from .business import (can_total, document_label, document_side, find_all, find_tax_table,
                       find_terms, is_posted, money, original_tax_table, original_terms,
                       parse_number, raw, seek)
from .errors import conflict, invalid
from .ops_accounts import BUSINESS
from .registry import op
from .values import UNSET, check_version, content_version, parse_date, parse_text

_TERM_TYPES = {"days": c.GNC_TERM_TYPE_DAYS, "day_of_month": c.GNC_TERM_TYPE_PROXIMO}
_TAX_TYPES = {"percent": c.GNC_AMT_TYPE_PERCENT, "amount": c.GNC_AMT_TYPE_VALUE}
_name_of = {value: key for key, value in _TAX_TYPES.items()}


def _whole(value, field, low, high):
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise invalid(f"Enter a whole number from {low} to {high}.", field)
    return value


def _own_name(things, name, own):
    name = parse_text(name, "name", required=True, limit=200)
    if any(t["name"] == name and t["id"] != own for t in things):
        raise conflict("That name is already in use.", "name")
    return name


# Billing terms

def serialize_terms(terms):
    content = {
        "id": nb.guid(terms),
        "name": c.gncBillTermGetName(terms) or "",
        "description": c.gncBillTermGetDescription(terms) or "",
        "type": next(k for k, v in _TERM_TYPES.items() if v == c.gncBillTermGetType(terms)),
        "due_days": c.gncBillTermGetDueDays(terms),
        "discount_days": c.gncBillTermGetDiscountDays(terms),
        "discount": money(nb.exact(c.gncBillTermGetDiscount(terms))),
        "cutoff": c.gncBillTermGetCutoff(terms),
    }
    return content | {"version": content_version(content)}


def _all_terms(book):
    # The bindings give these the wrong type, so look each one up by its id.
    found = [find_terms(book, nb.guid(t.this)) for t in find_all(book, "gncBillTerm")]
    shown = [serialize_terms(t) for t in found if c.gncBillTermGetParent(t) is None]
    return sorted(shown, key=lambda t: (t["name"].casefold(), t["id"]))


@op("terms.list", write=False)
def list_terms(book):
    return {"items": _all_terms(book), "next_cursor": None}


@op("terms.get", write=False)
def get_terms(book, *, id):
    return serialize_terms(find_terms(book, id))


@op("terms.due_date", write=False)
def due_date(book, *, id, date):
    """The date a document posted on `date` would be due."""
    return {"due_date": terms_due(find_terms(book, id), parse_date(date)).isoformat()}


def terms_due(terms, day):
    return c.gncBillTermComputeDueDate(terms, nb.day_time(day)).date()


def _read_terms(book, own, given):
    """`given` holds every field. Checks them together, because the type sets the ranges."""
    kind = given["type"]
    if kind not in _TERM_TYPES:
        raise invalid("The type must be days or day_of_month.", "type")
    top = 3650 if kind == "days" else 31
    low = 0 if kind == "days" else 1
    values = {
        "Name": _own_name(_all_terms(book), given["name"], own),
        "Description": parse_text(given["description"], "description"),
        "Type": _TERM_TYPES[kind],
        "DueDays": _whole(given["due_days"], "due_days", low, top),
        "DiscountDays": _whole(given["discount_days"], "discount_days", 0, top),
        "Cutoff": _whole(given["cutoff"], "cutoff", -28, 31),
    }
    discount = parse_number(given["discount"], "discount")
    if not 0 <= nb.exact(discount) <= 100:
        raise invalid("Enter a percentage from 0 to 100.", "discount")
    if kind == "days" and values["DiscountDays"] > values["DueDays"]:
        raise invalid("The discount cannot last longer than the time to pay.", "discount_days")
    return values | {"Discount": raw(discount)}


def _apply_terms(terms, values):
    c.gncBillTermBeginEdit(terms)
    for name, value in values.items():
        getattr(c, f"gncBillTermSet{name}")(terms, value)
    c.gncBillTermChanged(terms)
    c.gncBillTermCommitEdit(terms)


@op("terms.create", write=True)
def create_terms(book, *, name, description="", type="days", due_days=0, discount_days=0,
                 discount="0", cutoff=0, request_id=None):
    guid = book.request_guid("terms.create", request_id)
    if guid and (existing := seek(book, guid, c.gncBillTermLookup)) is not None:
        return serialize_terms(existing)
    values = _read_terms(book, None, {
        "name": name, "description": description, "type": type, "due_days": due_days,
        "discount_days": discount_days, "discount": discount, "cutoff": cutoff})
    terms = c.gncBillTermCreate(book.qof.instance)
    if guid:
        native.set_guid(terms, guid)
    _apply_terms(terms, values)
    return serialize_terms(terms)


@op("terms.update", write=True)
def update_terms(book, *, id, version, name=UNSET, description=UNSET, type=UNSET,
                 due_days=UNSET, discount_days=UNSET, discount=UNSET, cutoff=UNSET):
    terms = original_terms(find_terms(book, id))
    now = serialize_terms(terms)
    check_version(version, now["version"])
    given = {"name": name, "description": description, "type": type, "due_days": due_days,
             "discount_days": discount_days, "discount": discount, "cutoff": cutoff}
    values = _read_terms(book, now["id"], {k: now[k] if v is UNSET else v
                                           for k, v in given.items()})
    _apply_terms(terms, values)
    return serialize_terms(terms)


# Tax tables

def serialize_tax_table(book, table):
    entries = []
    for account_id, kind, amount in nb.tax_entries(table):
        account = book.find_account(account_id)
        entries.append({"account_id": account_id,
                        "account_name": account.get_full_name() if account else "",
                        "type": _name_of[kind], "amount": money(amount)})
    content = {"id": nb.guid(table), "name": c.gncTaxTableGetName(table) or "",
               "entries": entries}
    own = content | {"entries": [{k: v for k, v in e.items() if k != "account_name"}
                                 for e in entries]}
    return content | {"version": content_version(own)}


def _all_tax_tables(book):
    shown = [serialize_tax_table(book, t) for t in find_all(book, "gncTaxTable")
             if c.gncTaxTableGetParent(t) is None]
    return sorted(shown, key=lambda t: (t["name"].casefold(), t["id"]))


@op("tax_tables.list", write=False)
def list_tax_tables(book):
    return {"items": _all_tax_tables(book), "next_cursor": None}


@op("tax_tables.get", write=False)
def get_tax_table(book, *, id):
    return serialize_tax_table(book, find_tax_table(book, id))


def _read_entries(book, entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= 20:
        raise invalid("A tax table needs between 1 and 20 rates.", "entries")
    checked = []
    for index, given in enumerate(entries):
        field = f"entries.{index}"
        if (not isinstance(given, dict)
                or given.keys() - {"account_id", "account_name", "type", "amount"}):
            raise invalid("Each rate needs an account, a type and an amount.", field)
        account = book.account(given.get("account_id"), f"{field}.account_id")
        if account.GetPlaceholder() or account.GetType() in BUSINESS:
            raise invalid("Choose an ordinary account for the tax.", f"{field}.account_id")
        kind = given.get("type", "percent")
        if kind not in _TAX_TYPES:
            raise invalid("The type must be percent or amount.", f"{field}.type")
        amount = parse_number(given.get("amount"), f"{field}.amount")
        if amount.num() < 0 or (kind == "percent" and nb.exact(amount) > 100):
            raise invalid("Enter a rate from 0 to 100." if kind == "percent"
                          else "This cannot be negative.", f"{field}.amount")
        checked.append((account, _TAX_TYPES[kind], amount))
    return checked


def _add_entries(table, entries):
    for account, kind, amount in entries:
        entry = c.gncTaxTableEntryCreate()
        c.gncTaxTableEntrySetAccount(entry, account.instance)
        c.gncTaxTableEntrySetType(entry, kind)
        c.gncTaxTableEntrySetAmount(entry, raw(amount))
        c.gncTaxTableAddEntry(table, entry)


@op("tax_tables.create", write=True)
def create_tax_table(book, *, name, entries, request_id=None):
    guid = book.request_guid("tax_tables.create", request_id)
    if guid and (existing := seek(book, guid, c.gncTaxTableLookup)) is not None:
        return serialize_tax_table(book, existing)
    name = _own_name(_all_tax_tables(book), name, None)
    entries = _read_entries(book, entries)
    table = c.gncTaxTableCreate(book.qof.instance)
    if guid:
        native.set_guid(table, guid)
    c.gncTaxTableBeginEdit(table)
    c.gncTaxTableSetName(table, name)
    _add_entries(table, entries)
    c.gncTaxTableCommitEdit(table)
    return serialize_tax_table(book, table)


def _draft_without_total(book):
    """A draft the engine could not add up, which would make every list of drafts fail."""
    for document in find_all(book, "gncInvoice"):
        side = document_side(document)
        if side and not is_posted(document) and not can_total(document, side):
            return document
    return None


def _restore(table, entries):
    """Take back rates that were only tried. Nothing has been saved."""
    nb.clear_tax_entries(table)
    _add_entries(table, [(account, kind, gnucash.GncNumeric(amount.numerator, amount.denominator))
                         for account, kind, amount in entries])
    nb.mark_unchanged(table)
    c.gncTaxTableCommitEdit(table)


@op("tax_tables.update", write=True)
def update_tax_table(book, *, id, version, name=UNSET, entries=UNSET):
    table = original_tax_table(find_tax_table(book, id))
    now = serialize_tax_table(book, table)
    check_version(version, now["version"])
    if name is not UNSET:
        name = _own_name(_all_tax_tables(book), name, now["id"])
    if entries is not UNSET:
        entries = _read_entries(book, entries)
    c.gncTaxTableBeginEdit(table)
    if entries is not UNSET:
        before = [(book.find_account(a), kind, amount) for a, kind, amount in nb.tax_entries(table)]
        nb.clear_tax_entries(table)
        _add_entries(table, entries)
        stuck = _draft_without_total(book)
        if stuck is not None:
            _restore(table, before)
            raise conflict(f"{document_label(stuck)} is a draft with so many decimal places that "
                           "its tax could not be worked out at these rates. Use fewer decimal "
                           "places there or here.", "entries")
    if name is not UNSET:
        c.gncTaxTableSetName(table, name)
    c.gncTaxTableChanged(table)
    c.gncTaxTableCommitEdit(table)
    return serialize_tax_table(book, table)
