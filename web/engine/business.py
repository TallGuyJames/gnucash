"""What the business operations share: customers and vendors, documents and lots.

A "document" is an invoice, a bill or a credit note. The engine keeps all three in one type.
Amounts in lots are signed as the account sees them; `Side.sign` turns them into "what is
owed", positive for an open invoice or bill.
"""
import datetime
from dataclasses import dataclass, replace
from fractions import Fraction

import gnucash
from gnucash import gnucash_core_c as c

from . import native_business as nb
from .book import commodity_name
from .errors import invalid, not_found
from .values import format_ratio, parse_decimal


@dataclass(frozen=True)
class Side:
    owner: str  # "customer" or "vendor"
    document: str  # "invoice" or "bill"
    prefix: str  # of the engine's functions for the owner
    entry: str  # of the engine's functions for lines
    owner_type: int
    account_type: int
    sign: int

    def get(self, owner, name):
        return getattr(c, f"{self.prefix}Get{name}")(owner)

    def set(self, owner, name, value):
        getattr(c, f"{self.prefix}Set{name}")(owner, value)

    @property
    def is_customer(self):
        return self.sign == 1


CUSTOMER = Side("customer", "invoice", "gncCustomer", "Inv", c.GNC_OWNER_CUSTOMER,
                c.ACCT_TYPE_RECEIVABLE, 1)
VENDOR = Side("vendor", "bill", "gncVendor", "Bill", c.GNC_OWNER_VENDOR,
              c.ACCT_TYPE_PAYABLE, -1)
SIDES = (CUSTOMER, VENDOR)
# A quote is an invoice that is never posted, marked by a slot that holds the customer's answer.
# As a side of its own it is found by nothing that looks for invoices.
QUOTE = replace(CUSTOMER, document="quote")
QUOTE_ANSWER, QUOTE_UNTIL = "gncweb-quote", "gncweb-quote-until"


def side_of(owner_type):
    return next((side for side in SIDES if side.owner_type == owner_type), None)


def money(value, fraction=1):
    value = Fraction(value)
    return format_ratio(value.numerator, value.denominator, fraction)


def raw(numeric):
    return numeric.instance


def parse_number(text, field, places=6, limit=10 ** 9):
    """A quantity, price or rate, kept short enough for the engine's 64-bit fractions."""
    value = parse_decimal(text, field)
    if value.denom() > 10 ** places:
        raise invalid(f"Use at most {places} decimal places.", field)
    if abs(nb.exact(value)) >= limit:
        raise invalid("That number is too large.", field)
    return value


def day_of(moment):
    return moment.date().isoformat() if moment is not None else None


# Finding things

def seek(book, guid, function):
    """The object with that GUID, or None. `function` is one of the engine's lookups."""
    return book._lookup(guid, lambda found, qof: function(qof, found))


def lookup(book, guid, function, what, field=None):
    found = seek(book, guid, function)
    if found is None:
        raise invalid(f"That {what} does not exist.", field) if field else not_found(what)
    return found


def find_all(book, type_name):
    query = gnucash.Query()
    try:
        query.search_for(type_name)
        query.set_book(book.qof)
        return query.run()
    finally:
        query.destroy()


def find_owner(book, side, guid, field=None):
    return lookup(book, guid, getattr(c, f"{side.prefix}Lookup"), side.owner, field)


def any_owner(book, guid, field="owner_id"):
    """(side, owner) for the id of a customer or a vendor."""
    for side in SIDES:
        owner = seek(book, guid, getattr(c, f"{side.prefix}Lookup"))
        if owner is not None:
            return side, owner
    raise invalid("That customer or vendor does not exist.", field)


def find_terms(book, guid, field=None):
    return lookup(book, guid, c.gncBillTermLookup, "billing term", field)


def find_tax_table(book, guid, field=None):
    return lookup(book, guid, c.gncTaxTableLookup, "tax table", field)


def original(thing, get_parent):
    """Posted documents hold private copies of terms and tax tables. Name the original."""
    return (get_parent(thing) or thing) if thing is not None else None


def original_terms(terms):
    return original(terms, c.gncBillTermGetParent)


def original_tax_table(table):
    return original(table, c.gncTaxTableGetParent)


# Lots and accounts

def owner_accounts(book, side):
    """Every receivable (or payable) account."""
    return [a for a in book.root.get_descendants() if a.GetType() == side.account_type]


def posting_account(book, side, guid, currency, field="account_id"):
    """The receivable or payable account to use: the one asked for, or the only one."""
    what = "receivable" if side.is_customer else "payable"
    if guid is not None:
        account = book.account(guid, field)
        if account.GetType() != side.account_type:
            raise invalid(f"Choose an accounts {what} account.", field)
        if commodity_name(account.GetCommodity()) != currency:
            raise invalid(f"Choose an account in {currency}.", field)
        if account.GetPlaceholder():
            raise invalid(f"{account.GetName()} only groups other accounts. "
                          "Choose one inside it.", field)
        return account
    usable = [a for a in owner_accounts(book, side) if not a.GetPlaceholder()
              and commodity_name(a.GetCommodity()) == currency]
    if not usable:
        raise invalid(f"Add an accounts {what} account in {currency} first.", field)
    if len(usable) > 1:
        raise invalid(f"Choose which accounts {what} account to use.", field)
    return usable[0]


def lots_of(account):
    return [getattr(lot, "instance", lot) for lot in account.GetLotList()]


def owner_lots(book, side, owner_id):
    """(account, lot) for everything posted for one owner."""
    return [(account, lot) for account in owner_accounts(book, side) for lot in lots_of(account)
            if nb.lot_owner(lot) == (side.owner_type, owner_id)]


def lot_splits(lot):
    return [gnucash.Split(instance=getattr(s, "instance", s))
            for s in c.gnc_lot_get_split_list(lot)]


def lot_balance(lot):
    return nb.exact(c.gnc_lot_get_balance(lot))


def lot_document(lot):
    return c.gncInvoiceGetInvoiceFromLot(lot) if lot is not None else None


def discard_if_empty(lots):
    for lot in lots:
        if c.gnc_lot_count_splits(lot) == 0:
            c.gnc_lot_destroy(lot)


def split_lot(split):
    lot = split.GetLot()
    return getattr(lot, "instance", lot)


def split_day(split):
    return split.GetParent().GetDate().date()


# Documents

def document_side(document):
    """Side of a document, or None for an employee's expenses."""
    owner = nb.invoice_owner(document)
    side = side_of(owner[0]) if owner else None
    return QUOTE if side == CUSTOMER and nb.get_slot(document, QUOTE_ANSWER) else side


def document_owner(document):
    """(GUID, name) of the customer or vendor behind a document."""
    owner_type, owner_id = nb.invoice_owner(document)
    _, owner = c.gncInvoiceGetOwner(document)
    return owner_id, c.gncOwnerGetName(owner) or ""


def is_posted(document):
    return c.gncInvoiceIsPosted(document)


def document_total(document):
    return nb.exact(c.gncInvoiceGetTotal(document))


def can_total(document, side):
    """Whether the engine can work out every amount of a draft with the tax tables as they are."""
    lines = []
    for entry in c.gncInvoiceGetEntries(document):
        get = lambda name: getattr(c, f"gncEntryGet{side.entry}{name}")(entry)  # noqa: E731
        lines.append((
            nb.exact(c.gncEntryGetQuantity(entry)), nb.exact(get("Price")),
            get("TaxTable") if get("Taxable") else None, get("TaxIncluded"),
            *((nb.exact(get("Discount")), get("DiscountType"), get("DiscountHow"))
              if side.is_customer else (0, c.GNC_AMT_TYPE_VALUE, c.GNC_DISC_PRETAX))))
    return nb.can_compute(lines)


def document_direction(document, side):
    """+1 or -1: turns a lot amount into the document's own positive terms."""
    return -side.sign if c.gncInvoiceGetIsCreditNote(document) else side.sign


def remaining(document, side):
    """What is left to pay, or left to use of a credit note."""
    return document_direction(document, side) * lot_balance(
        c.gncInvoiceGetPostedLot(document))


def due_day(document):
    moment = c.gncInvoiceGetDateDue(document) if is_posted(document) else None
    return moment.date() if moment else None


def status_of(document, side):
    if side == QUOTE:
        answer, until = nb.get_slot(document, QUOTE_ANSWER), nb.get_slot(document, QUOTE_UNTIL)
        late = answer == "open" and until and until < datetime.date.today().isoformat()
        return "expired" if late else answer
    if not is_posted(document):
        return "draft"
    left = remaining(document, side)
    if not left:
        return "paid"
    if c.gncInvoiceGetIsCreditNote(document):
        return "credit"
    due = due_day(document)
    if due and due < datetime.date.today():
        return "overdue"
    return "open" if left == document_total(document) else "partly_paid"


def document_label(document):
    kind = ("Quote" if document_side(document) == QUOTE
            else c.gncInvoiceGetTypeString(document).capitalize())
    return f"{kind} {c.gncInvoiceGetID(document)}"


def summary(document, side):
    """The fields a list shows."""
    fraction = c.gnc_commodity_get_fraction(c.gncInvoiceGetCurrency(document))
    owner_id, owner_name = document_owner(document)
    posted = is_posted(document)
    total = document_total(document)
    left = remaining(document, side) if posted else total
    quote = {"valid_until": nb.get_slot(document, QUOTE_UNTIL) or None} if side == QUOTE else {}
    return quote | {
        "id": nb.guid(document),
        "kind": side.document,
        "credit_note": c.gncInvoiceGetIsCreditNote(document),
        "number": c.gncInvoiceGetID(document) or "",
        "owner_id": owner_id,
        "owner_name": owner_name,
        "reference": c.gncInvoiceGetBillingID(document) or "",
        "date_opened": day_of(c.gncInvoiceGetDateOpened(document)),
        "date_posted": day_of(c.gncInvoiceGetDatePosted(document)) if posted else None,
        "due_date": day_of(c.gncInvoiceGetDateDue(document)) if posted else None,
        "currency": c.gnc_commodity_get_mnemonic(c.gncInvoiceGetCurrency(document)),
        "total": money(total, fraction),
        "balance": money(left, fraction),
        "status": status_of(document, side),
    }
