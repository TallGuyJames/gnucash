"""Invoices and bills, with their credit notes: drafts, posting and unposting. And quotes.

A draft is only a document. Posting makes the engine write the transaction and open a lot,
which then tracks what is still owed. A posted document is changed by unposting it first.
"""
import datetime
from dataclasses import dataclass

import gnucash
from gnucash import gnucash_core_c as c

from . import native, native_business as nb, ops_owners, ops_setup
from .book import commodity_name
from .business import (CUSTOMER, QUOTE, QUOTE_ANSWER, QUOTE_UNTIL, VENDOR, day_of, document_direction,
                       document_label, document_owner, document_side, find_all, find_owner,
                       find_tax_table, find_terms, is_posted, lookup, lot_balance, lot_document,
                       lot_splits, money, original_tax_table, original_terms, parse_number,
                       posting_account, raw, remaining, seek, split_day, split_lot, status_of,
                       summary)
from .closing import any_closed, check_not_closed, check_open, closed_through
from .errors import conflict, invalid, not_found
from .ops_accounts import BUSINESS
from .ops_owners import new_number, open_credits
from .ops_terms import terms_due
from .ops_transactions import _after, _confirm, _date_range, _has_reconciled
from .registry import op
from .values import (UNSET, check_version, content_version, parse_bool, parse_date, parse_limit,
                     parse_text)

STATUSES = ("draft", "open", "partly_paid", "paid", "overdue", "credit")
MAX_LINES = 500
QUOTE_STATUSES = ("open", "accepted", "declined", "expired")
PRINTED_NOTE = "gncweb-printed-note"  # the slot for text the customer sees
QUOTE_INTRO = "gncweb-quote-intro"  # printed above the prices
FROM_QUOTE = "gncweb-from-quote"  # on an invoice: the id of the quote it was made from
_SLOTS = {"printed_note": PRINTED_NOTE, "intro": QUOTE_INTRO, "valid_until": QUOTE_UNTIL,
          "answer": QUOTE_ANSWER, "from_quote": FROM_QUOTE}
MAX_INTRO = 10000
_DISCOUNT_TYPES = {"percent": c.GNC_AMT_TYPE_PERCENT, "amount": c.GNC_AMT_TYPE_VALUE}
_DISCOUNT_HOW = {"before_tax": c.GNC_DISC_PRETAX, "same_time": c.GNC_DISC_SAMETIME,
                 "after_tax": c.GNC_DISC_POSTTAX}
_LINE_FIELDS = {"id", "date", "description", "action", "notes", "account_id", "quantity",
                "price", "taxable", "tax_table_id", "tax_included", "discount",
                "discount_type", "discount_how"}
_DERIVED = {"account_name", "tax_table_name", "subtotal", "tax"}  # sent back unchanged, ignored


def _key(mapping, value):
    return next(key for key, known in mapping.items() if known == value)


def _entries(document):
    return c.gncInvoiceGetEntries(document)


def _stored_discount(discount, kind, credit_note):
    """The engine keeps a credit note's quantities negative, but takes a fixed discount as it
    is, so it would add to the credit. Kept negative too, it takes away as on an invoice."""
    return -discount if credit_note and kind == c.GNC_AMT_TYPE_VALUE else discount


def _serialize_line(book, document, side, entry, fraction):
    get = lambda name: getattr(c, f"gncEntryGet{side.entry}{name}")(entry)  # noqa: E731
    credit_note = c.gncInvoiceGetIsCreditNote(document)
    account = get("Account")
    account = gnucash.Account(instance=account) if account is not None else None
    table = original_tax_table(get("TaxTable"))
    line = {
        "id": nb.guid(entry),
        "date": day_of(c.gncEntryGetDate(entry)),
        "description": c.gncEntryGetDescription(entry) or "",
        "action": c.gncEntryGetAction(entry) or "",
        "notes": c.gncEntryGetNotes(entry) or "",
        "account_id": nb.guid(account),
        "account_name": account.get_full_name() if account else "",
        "quantity": money(nb.exact(c.gncEntryGetDocQuantity(entry, credit_note))),
        "price": money(nb.exact(get("Price")), fraction),
        "taxable": get("Taxable"),
        "tax_table_id": nb.guid(table),
        "tax_table_name": (c.gncTaxTableGetName(table) or "") if table is not None else "",
        "tax_included": get("TaxIncluded"),
        "subtotal": money(nb.exact(c.gncEntryGetDocValue(
            entry, True, side.is_customer, credit_note)), fraction),
        "tax": money(nb.exact(c.gncEntryGetDocTaxValue(
            entry, True, side.is_customer, credit_note)), fraction),
    }
    if side.is_customer:
        line |= {"discount": money(_stored_discount(nb.exact(get("Discount")),
                                                    get("DiscountType"), credit_note)),
                 "discount_type": _key(_DISCOUNT_TYPES, get("DiscountType")),
                 "discount_how": _key(_DISCOUNT_HOW, get("DiscountHow"))}
    return line


def _applied(document, side):
    """What has been set against a posted document: payments, and credit notes or invoices."""
    fraction = c.gnc_commodity_get_fraction(c.gncInvoiceGetCurrency(document))
    own, rows = nb.guid(c.gncInvoiceGetPostedTxn(document)), {}
    for split in lot_splits(c.gncInvoiceGetPostedLot(document)):
        transaction = split.GetParent()
        guid = nb.guid(transaction)
        if guid == own:
            continue
        row = rows.setdefault(guid, [transaction, 0])
        row[1] -= document_direction(document, side) * nb.exact(split.GetAmount())
    result = []
    for guid, (transaction, amount) in rows.items():
        link = transaction.GetTxnType() == c.TXN_TYPE_LINK
        others = [lot_document(split_lot(s)) for s in transaction.GetSplitList()] if link else []
        result.append({
            "transaction_id": guid,
            "kind": "credit" if link else "payment",
            "date": transaction.GetDate().date().isoformat(),
            "number": transaction.GetNum() or "",
            "amount": money(amount, fraction),
            "documents": [{"id": nb.guid(d), "label": document_label(d)} for d in others
                          if d is not None and nb.guid(d) != nb.guid(document)],
        })
    return sorted(result, key=lambda row: (row["date"], row["transaction_id"]))


def serialize(book, document, side):
    fraction = c.gnc_commodity_get_fraction(c.gncInvoiceGetCurrency(document))
    terms = original_terms(c.gncInvoiceGetTerms(document))
    posted = is_posted(document)
    content = summary(document, side) | {
        "terms_id": nb.guid(terms),
        "terms_name": (c.gncBillTermGetName(terms) or "") if terms is not None else "",
        "notes": c.gncInvoiceGetNotes(document) or "",
        "printed_note": nb.get_slot(document, PRINTED_NOTE),
        "lines": [_serialize_line(book, document, side, e, fraction) for e in _entries(document)],
        "subtotal": money(nb.exact(c.gncInvoiceGetTotalSubtotal(document)), fraction),
        "tax": money(nb.exact(c.gncInvoiceGetTotalTax(document)), fraction),
        "posted_account_id": nb.guid(c.gncInvoiceGetPostedAcc(document)) if posted else None,
        "transaction_id": nb.guid(c.gncInvoiceGetPostedTxn(document)) if posted else None,
    }
    if side == QUOTE:
        content["intro"] = nb.get_slot(document, QUOTE_INTRO)
    # Payments, statuses and other people's names change without this document changing.
    own = {k: v for k, v in content.items()
           if k not in ("owner_name", "terms_name", "status", "balance")}
    if side == QUOTE:
        own["answer"] = nb.get_slot(document, QUOTE_ANSWER)
        content["invoices"] = [
            {"id": nb.guid(d), "number": c.gncInvoiceGetID(d) or ""}
            for d in find_all(book, "gncInvoice") if nb.get_slot(d, FROM_QUOTE) == content["id"]]
        # Two people who both see an accepted quote without an invoice must not both make one.
        own["invoices"] = sorted(i["id"] for i in content["invoices"])
    own["lines"] = [{k: v for k, v in line.items()
                     if k not in ("account_name", "tax_table_name")} for line in own["lines"]]
    taxes = []
    for account_id, amount in nb.tax_totals(document):
        account = book.find_account(account_id)
        taxes.append({"account_id": account_id,
                      "account_name": account.get_full_name() if account else "",
                      "amount": money(amount, fraction)})
    return content | {"taxes": taxes, "applied": _applied(document, side) if posted else [],
                      "version": content_version(own)}


def find_document(book, side, guid, field=None):
    found = lookup(book, guid, c.gncInvoiceLookup, side.document, field)
    if document_side(found) != side:
        raise invalid(f"That {side.document} does not exist.", field) if field \
            else not_found(side.document)
    return found


# Lines

@dataclass
class _Line:
    """A line as requested, fully checked, not yet applied."""
    entry: object  # the existing line, when editing
    day: datetime.date
    texts: tuple
    account: gnucash.Account
    quantity: object
    price: object
    taxable: bool
    table: object
    tax_included: bool
    discount: object
    discount_type: int
    discount_how: int


def _choice(value, choices, field):
    if not isinstance(value, str) or value not in choices:
        raise invalid(f"Choose one of: {', '.join(choices)}.", field)
    return choices[value]


def _defaults(book, side, owner, day):
    """What the customer's or vendor's record says about new lines."""
    table = (side.get(owner, "TaxTable") if side.get(owner, "TaxTableOverride")
             else c.gncTaxTableGetDefault(book.qof.instance, side.owner_type))
    table = original_tax_table(table)
    return {"date": day.isoformat(), "description": "", "action": "", "notes": "",
            "quantity": "1", "taxable": table is not None, "tax_table_id": nb.guid(table),
            "tax_included": side.get(owner, "TaxIncluded") == c.GNC_TAXINCLUDED_YES,
            "discount": money(nb.exact(side.get(owner, "Discount")))
            if side.is_customer else "0",
            "discount_type": "percent", "discount_how": "before_tax"}


def _read_lines(book, side, currency, credit_note, lines, defaults, existing={}, current={}):
    if not isinstance(lines, list) or len(lines) > MAX_LINES:
        raise invalid(f"Send a list of at most {MAX_LINES} lines.", "lines")
    checked, used = [], set()
    for index, given in enumerate(lines):
        at = f"lines.{index}"
        if not isinstance(given, dict):
            raise invalid("Each line must be an object.", at)
        extra = given.keys() - _LINE_FIELDS - _DERIVED
        if extra:
            raise invalid(f"Unknown line field: {sorted(map(str, extra))[0]}.", at)
        entry = None
        if given.get("id") is not None:
            entry = existing.get(given["id"]) if isinstance(given["id"], str) else None
            if entry is None or given["id"] in used:
                raise invalid("That line is not part of this document.", f"{at}.id")
            used.add(given["id"])
        # An existing line keeps what is left out; a new one follows the customer or vendor.
        full = (current[given["id"]] if entry is not None else defaults) | given
        account = book.account(full.get("account_id"), f"{at}.account_id")
        _check_account(account, currency, f"{at}.account_id")
        quantity = parse_number(full["quantity"], f"{at}.quantity")
        if "price" not in full:
            raise invalid("Enter a price.", f"{at}.price")
        price = parse_number(full["price"], f"{at}.price")
        if abs(nb.exact(quantity) * nb.exact(price)) >= 10 ** 12:
            raise invalid("That line is too large.", at)
        taxable = parse_bool(full["taxable"], f"{at}.taxable")
        table = full["tax_table_id"]
        if table is not None:
            table = original_tax_table(find_tax_table(book, table, f"{at}.tax_table_id"))
            _check_tax_table(book, table, currency, credit_note and taxable,
                             f"{at}.tax_table_id")
        elif taxable and not (entry is not None and current[given["id"]]["taxable"]
                              and current[given["id"]]["tax_table_id"] is None):
            raise invalid("Choose a tax table for this line, or mark it as not taxable.",
                          f"{at}.tax_table_id")
        discount = parse_number(full["discount"], f"{at}.discount") \
            if side.is_customer else None
        if side.is_customer:
            kind = _choice(full["discount_type"], _DISCOUNT_TYPES, f"{at}.discount_type")
            if discount.num() < 0 or (kind == c.GNC_AMT_TYPE_PERCENT
                                      and nb.exact(discount) > 100):
                raise invalid("Enter a discount that is not negative, or from 0 to 100 for a "
                              "percentage.", f"{at}.discount")
            how = _choice(full["discount_how"], _DISCOUNT_HOW, f"{at}.discount_how")
        else:
            kind = how = None
            if any(name in given for name in ("discount", "discount_type", "discount_how")):
                raise invalid("Bills have no discounts. Enter the price you were charged.",
                              f"{at}.discount")
        checked.append(_Line(
            entry, parse_date(full["date"], f"{at}.date"),
            tuple(parse_text(full[name], f"{at}.{name}")
                  for name in ("description", "action", "notes")),
            account, quantity, price, taxable, table,
            parse_bool(full["tax_included"], f"{at}.tax_included"), discount, kind, how))
        _check_digits(checked, at)
    return checked


def _check_digits(lines, field):
    """The engine works in fractions of 64-bit numbers. Refuse what it could not work out,
    because it would only print a warning and leave the amount out of the total."""
    if not nb.can_compute([
            (nb.exact(x.quantity), nb.exact(x.price), x.table if x.taxable else None,
             x.tax_included, nb.exact(x.discount) if x.discount else 0,
             x.discount_type or c.GNC_AMT_TYPE_VALUE, x.discount_how or c.GNC_DISC_PRETAX)
            for x in lines]):
        raise invalid("These numbers have too many digits to work out exactly. Use fewer "
                      "decimal places.", field)


def _check_account(account, currency, field):
    if account.GetPlaceholder():
        raise invalid(f"{account.GetName()} only groups other accounts. "
                      "Choose one inside it.", field)
    if account.GetType() in BUSINESS:
        raise invalid("A line cannot use a receivable or payable account.", field)
    if commodity_name(account.GetCommodity()) != currency:
        raise invalid(f"Choose an account in {currency}, like the rest of the document.", field)


def _check_tax_table(book, table, currency, credited, field):
    for account_id, kind, amount in nb.tax_entries(table):
        if credited and kind == c.GNC_AMT_TYPE_VALUE and amount:
            # The engine would charge it once more instead of giving it back.
            raise invalid("A credit note cannot use a tax with a fixed amount. Mark the line as "
                          "not taxable, and add the tax as a line of its own.", field)
        account = book.find_account(account_id)
        if account is None or commodity_name(account.GetCommodity()) != currency:
            raise invalid(f"That tax table uses an account that is not in {currency}.", field)


def _apply_line(book, document, side, line, position):
    entry = line.entry
    if entry is None:
        entry = c.gncEntryCreate(book.qof.instance)
    put = lambda name, value: getattr(  # noqa: E731
        c, f"gncEntrySet{side.entry}{name}")(entry, value)
    c.gncEntryBeginEdit(entry)
    c.gncEntrySetDate(entry, nb.day_time(line.day))
    # The engine orders lines by date, then by time entered. This keeps the order given.
    c.gncEntrySetDateEntered(entry, position)
    for name, text in zip(("Description", "Action", "Notes"), line.texts):
        getattr(c, f"gncEntrySet{name}")(entry, text)
    c.gncEntrySetDocQuantity(entry, raw(line.quantity), c.gncInvoiceGetIsCreditNote(document))
    put("Account", line.account.instance)
    put("Price", raw(line.price))
    put("Taxable", line.taxable)
    put("TaxTable", line.table)
    put("TaxIncluded", line.tax_included)
    if side.is_customer:
        discount = _stored_discount(nb.exact(line.discount), line.discount_type,
                                    c.gncInvoiceGetIsCreditNote(document))
        put("Discount", raw(gnucash.GncNumeric(discount.numerator, discount.denominator)))
        put("DiscountType", line.discount_type)
        put("DiscountHow", line.discount_how)
    if line.entry is None:
        (c.gncInvoiceAddEntry if side.is_customer else c.gncBillAddEntry)(document, entry)
    c.gncEntryCommitEdit(entry)


def _apply_lines(book, document, side, lines):
    kept = {nb.guid(line.entry) for line in lines if line.entry is not None}
    for entry in _entries(document):
        if nb.guid(entry) not in kept:
            (c.gncInvoiceRemoveEntry if side.is_customer
             else c.gncBillRemoveEntry)(document, entry)
            c.gncEntryBeginEdit(entry)
            c.gncEntryDestroy(entry)
    start = int(datetime.datetime.now().timestamp())
    for position, line in enumerate(lines):
        _apply_line(book, document, side, line, start + position)
    c.gncInvoiceSortEntries(document)


# Drafts

def _numbers(book, side):
    return {c.gncInvoiceGetID(d): nb.guid(d) for d in find_all(book, "gncInvoice")
            if document_side(d) == side}


def _read_header(book, side, own_id, given):
    out = {}
    for field, value in given.items():
        if field == "number":
            value = parse_text(value, field, required=True, limit=100)
            if _numbers(book, side).get(value, own_id) != own_id:
                other = "quote" if side == QUOTE else f"{side.document} or credit note"
                raise conflict(f"Another {other} already has that number.", field)
        elif field == "date_opened":
            value = parse_date(value, field)
        elif field == "valid_until":
            value = parse_date(value, field).isoformat() if value else ""
        elif field == "intro":
            value = parse_text(value, field, limit=MAX_INTRO)
        elif field == "terms_id":
            value = None if value is None else original_terms(find_terms(book, value, field))
        else:
            value = parse_text(value, field)
        out[field] = value
    return out


def _apply_header(document, values):
    for field, value in values.items():
        if field in _SLOTS:
            nb.set_slot(document, _SLOTS[field], value)
            continue
        if field == "date_opened":
            value = nb.day_time(value)
        name = {"number": "ID", "date_opened": "DateOpened", "terms_id": "Terms",
                "reference": "BillingID", "notes": "Notes"}[field]
        getattr(c, f"gncInvoiceSet{name}")(document, value)


def _create(book, side, owner_id, date_opened, number, terms_id, reference, notes, printed_note,
            credit_note, lines, request_id, **extra):
    guid = book.request_guid(f"{side.document}s.create", request_id)
    if guid and (existing := seek(book, guid, c.gncInvoiceLookup)) is not None:
        return serialize(book, existing, side)
    owner = find_owner(book, side, owner_id, "owner_id")
    parse_bool(credit_note, "credit_note")
    if printed_note is UNSET:
        printed_note = (ops_setup.default_printed_note(book)
                        if side == CUSTOMER and not credit_note else "")
    given = extra | {"date_opened": date_opened or datetime.date.today().isoformat(),
             "reference": reference, "notes": notes, "printed_note": printed_note,
             "terms_id": nb.guid(original_terms(side.get(owner, "Terms")))
             if terms_id is UNSET else terms_id}
    if number is not None:
        given["number"] = number
    header = _read_header(book, side, None, given)
    currency = side.get(owner, "Currency")
    checked = _read_lines(book, side, c.gnc_commodity_get_mnemonic(currency), credit_note, lines,
                          _defaults(book, side, owner, header["date_opened"]))
    if "number" not in header:
        header["number"] = _quote_number(book) if side == QUOTE else new_number(
            _numbers(book, side), lambda: c.gncInvoiceNextID(book.qof.instance, owner))

    document = c.gncInvoiceCreate(book.qof.instance)
    if guid:
        native.set_guid(document, guid)
    c.gncInvoiceBeginEdit(document)
    c.gncInvoiceSetOwner(document, owner)
    c.gncInvoiceSetCurrency(document, currency)
    c.gncInvoiceSetIsCreditNote(document, credit_note)
    _apply_header(document, header)
    c.gncInvoiceCommitEdit(document)
    _apply_lines(book, document, side, checked)
    return serialize(book, document, side)


def _quote_number(book):
    """One more than the highest. The engine's own counter would leave gaps in the invoices."""
    used = [int(n[2:]) for n in _numbers(book, QUOTE)
            if n[:2] == "Q-" and n[2:].isascii() and n[2:].isdigit()]
    return f"Q-{max(used, default=0) + 1:04}"


def _draft(book, side, id, version, action):
    document = find_document(book, side, id)
    now = serialize(book, document, side)
    check_version(version, now["version"])
    if is_posted(document):
        raise conflict(f"This {side.document} is posted. Unpost it before you {action} it.")
    return document, now


def _update(book, side, id, version, given, lines):
    document, now = _draft(book, side, id, version, "change")
    header = _read_header(book, side, id, {k: v for k, v in given.items() if v is not UNSET})
    if lines is not UNSET:
        owner = find_owner(book, side, now["owner_id"])
        day = c.gncInvoiceGetDateOpened(document).date()
        checked = _read_lines(
            book, side, now["currency"], now["credit_note"], lines,
            _defaults(book, side, owner, header.get("date_opened", day)),
            {nb.guid(e): e for e in _entries(document)}, {x["id"]: x for x in now["lines"]})
    c.gncInvoiceBeginEdit(document)
    _apply_header(document, header)
    c.gncInvoiceCommitEdit(document)
    if lines is not UNSET:
        _apply_lines(book, document, side, checked)
    return serialize(book, document, side)


def _copied_lines(source, day):
    return [{k: v for k, v in line.items() if k in _LINE_FIELDS and k != "id"} | {"date": day}
            for line in source["lines"]]


def _duplicate(book, side, id, credit_note, date_opened, request_id):
    """A new draft with the same lines. `credit_note` can turn an invoice into its credit."""
    source = serialize(book, find_document(book, side, id), side)
    day = date_opened or datetime.date.today().isoformat()
    lines = _copied_lines(source, day)
    credit = source["credit_note"] if credit_note is None else credit_note
    reference = source["number"] if credit and not source["credit_note"] else source["reference"]
    # How to pay an invoice does not belong on its credit note.
    printed = source["printed_note"] if credit == source["credit_note"] else ""
    return _create(book, side, source["owner_id"], day, None, source["terms_id"], reference,
                   source["notes"], printed, credit, lines, request_id)


# Posting

def _post(book, side, id, version, date, due_date, account_id, memo, apply_credit):
    document, now = _draft(book, side, id, version, "post")
    day = parse_date(date)
    check_open(book, day)
    memo = parse_text(memo, "memo")
    parse_bool(apply_credit, "apply_credit")
    if apply_credit and now["credit_note"]:
        raise invalid("Apply a credit note from the document it should pay.", "apply_credit")
    account = posting_account(book, side, account_id, now["currency"])
    if not now["lines"]:
        raise invalid("Add at least one line first.", "lines")
    if nb.exact(c.gncInvoiceGetTotal(document)) < 0:
        raise invalid("The total is negative. Use a credit note instead.", "lines")
    # Accounts may have changed since the draft was written.
    for index, line in enumerate(now["lines"]):
        field = f"lines.{index}.account_id"
        _check_account(book.account(line["account_id"], field), now["currency"], field)
        if line["taxable"] and line["tax_table_id"]:
            _check_tax_table(book, find_tax_table(book, line["tax_table_id"]), now["currency"],
                             now["credit_note"], f"lines.{index}.tax_table_id")
    terms = c.gncInvoiceGetTerms(document)
    due = (parse_date(due_date, "due_date") if due_date is not None
           else terms_due(terms, day) if terms is not None else day)
    if due < day:
        raise invalid("The due date cannot be before the posting date.", "due_date")
    credit_ids = apply_credit and _free_credits(
        book, side, document_owner(document)[0], nb.guid(account), day)[0]
    if c.gncInvoicePostToAccount(document, account.instance, nb.day_time(day), nb.day_time(due),
                                 memo, False, False) is None:
        raise RuntimeError("the engine did not post the document")
    if credit_ids:
        use_credit(book, side, document, credit_ids)
    return serialize(book, document, side)


def _free_credits(book, side, owner_id, account, day, target=()):
    """(ids that can be used without changing a closed period, ids that cannot) for a document
    posted on `day` whose lot holds the splits `target`.

    Using a payment moves it out of the unused payments in the aging of its own date. Credit notes are used through a link dated like the later
    of the two documents, but an earlier link of either one is extended and moved instead.
    """
    free, stuck, last = set(), set(), closed_through(book)
    for credit, lot in open_credits(book, side, owner_id):
        if credit["account_id"] != account:
            continue
        closed = False
        if last:
            splits = lot_splits(lot)
            if credit["kind"] == "payment":
                closed = any_closed(book, splits)
            else:
                both = [*splits, *target]
                closed = max(day, *map(split_day, both)) <= last or any(
                    s.GetParent().GetTxnType() == c.TXN_TYPE_LINK and split_day(s) <= last
                    for s in both)
        (stuck if closed else free).add(credit["id"])
    if stuck and not free:
        raise conflict(f"The unused credit belongs to the closed period, through {last}. Open "
                       "the period to use it.")
    return free, stuck


def use_credit(book, side, document, credit_ids):
    """Let the engine set open payments and credit notes against a document, oldest first.
    Returns True if anything was used."""
    target = c.gncInvoiceGetPostedLot(document)
    owner_type, owner_id = nb.invoice_owner(document)
    owner = find_owner(book, side, owner_id)
    account, start = nb.guid(c.gncInvoiceGetPostedAcc(document)), lot_balance(target)
    for credit, lot in open_credits(book, side, owner_id):
        if credit["account_id"] != account or credit["id"] not in credit_ids:
            continue
        before, exists = None, True
        # One pass moves one payment, and a lot can hold several.
        while exists and lot_balance(target) and lot_balance(target) != before:
            before = lot_balance(target)
            exists = nb.offset_lots(owner_type, owner, target, lot)
    return lot_balance(target) != start


def _apply_credit(book, side, id, credit_ids):
    document = find_document(book, side, id)
    if not is_posted(document) or c.gncInvoiceGetIsCreditNote(document):
        raise conflict(f"Credit can only be used on a posted {side.document}.")
    if not remaining(document, side):
        raise conflict(f"This {side.document} is already paid.")
    account = nb.guid(c.gncInvoiceGetPostedAcc(document))
    target = lot_splits(c.gncInvoiceGetPostedLot(document))
    usable, stuck = _free_credits(book, side, document_owner(document)[0], account,
                                  c.gncInvoiceGetDatePosted(document).date(), target)
    if credit_ids is not None:
        if not isinstance(credit_ids, list) or not credit_ids:
            raise invalid("Choose at least one credit.", "credit_ids")
        for index, credit in enumerate(credit_ids):
            if credit in stuck:
                raise conflict("That credit belongs to the closed period. Open the period to "
                               "use it.", f"credit_ids.{index}")
            if credit not in usable:
                raise invalid("That credit is not available.", f"credit_ids.{index}")
    elif not usable:
        raise conflict(f"This {side.owner} has no unused credit.")
    if not use_credit(book, side, document, usable if credit_ids is None else credit_ids):
        raise RuntimeError("the engine did not use the credit")
    return serialize(book, document, side)


def _unpost(book, side, id, version, confirm_reconciled):
    document = find_document(book, side, id)
    check_version(version, serialize(book, document, side)["version"])
    if not is_posted(document):
        raise conflict(f"This {side.document} is not posted.")
    if _applied(document, side):
        raise conflict(
            "This credit note has been used. Undo that first, then unpost it."
            if c.gncInvoiceGetIsCreditNote(document) else
            f"This {side.document} has payments or credits on it. Undo them first, then "
            "unpost it.")
    transaction = gnucash.Transaction(instance=c.gncInvoiceGetPostedTxn(document))
    check_not_closed(book, transaction)
    _confirm(confirm_reconciled, _has_reconciled(transaction))
    if not c.gncInvoiceUnpost(document, True):
        raise RuntimeError("the engine did not unpost the document")
    # Follow later changes to the terms again, as the engine already does for tax tables.
    c.gncInvoiceSetTerms(document, original_terms(c.gncInvoiceGetTerms(document)))
    return serialize(book, document, side)


def _list(book, side, text, status, owner_id, credit_note, date_from, date_to, limit, cursor):
    parse_limit(limit)
    text = parse_text(text, "text", limit=200).casefold()
    statuses = QUOTE_STATUSES if side == QUOTE else STATUSES
    if status is not None and status not in statuses:
        raise invalid(f"Choose one of: {', '.join(statuses)}.", "status")
    if owner_id is not None:
        find_owner(book, side, owner_id, "owner_id")
    if credit_note is not None:
        parse_bool(credit_note, "credit_note")
    first, last = _date_range(date_from, date_to)
    rows = []
    for document in find_all(book, "gncInvoice"):
        owner = nb.invoice_owner(document)
        if (not owner or document_side(document) != side or owner_id not in (None, owner[1])
                or credit_note not in (None, c.gncInvoiceGetIsCreditNote(document))):
            continue
        day = (c.gncInvoiceGetDatePosted(document) if is_posted(document)
               else c.gncInvoiceGetDateOpened(document)).date()
        if (first and day < first) or (last and day > last):
            continue
        if status is not None and status_of(document, side) != status:
            continue
        if text:
            _, holder = c.gncInvoiceGetOwner(document)
            words = [c.gncInvoiceGetID(document), c.gncInvoiceGetBillingID(document),
                     c.gncInvoiceGetNotes(document), c.gncOwnerGetName(holder),
                     *(c.gncEntryGetDescription(e) for e in _entries(document))]
            if not any(text in (word or "").casefold() for word in words):
                continue
        rows.append((day, c.gncInvoiceGetID(document) or "", nb.guid(document), document))
    rows.sort(key=lambda row: row[:3], reverse=True)
    items, next_cursor = [], None
    for *_, document in _after(rows, cursor, lambda row: row[2]):
        if len(items) == limit:
            next_cursor = items[-1]["id"]
            break
        items.append(summary(document, side))
    return {"items": items, "next_cursor": next_cursor}


def _register_reading(side):
    """What invoices.*, bills.* and quotes.* have in common."""
    group = f"{side.document}s"

    @op(f"{group}.list", write=False)
    def list_documents(book, *, text=None, status=None, owner_id=None, credit_note=None,
                       date_from=None, date_to=None, limit=100, cursor=None):
        return _list(book, side, text, status, owner_id, credit_note, date_from, date_to,
                     limit, cursor)

    @op(f"{group}.get", write=False)
    def get(book, *, id):
        return serialize(book, find_document(book, side, id), side)

    @op(f"{group}.print_data", write=False)
    def print_data(book, *, id):
        """Everything on the printed page, read at one moment."""
        document = find_document(book, side, id)
        shown = serialize(book, document, side)
        owner = find_owner(book, side, shown["owner_id"])
        terms = c.gncInvoiceGetTerms(document)
        for tax in shown["taxes"]:  # the full name would show how the accounts are arranged
            account = book.find_account(tax["account_id"])
            tax["account_name"] = account.GetName() if account else ""
        return {"document": shown, "owner": ops_owners.serialize(book, side, owner),
                "company": ops_setup.settings(book)["company"],
                "terms": (c.gncBillTermGetDescription(terms) or c.gncBillTermGetName(terms) or "")
                if terms is not None else ""}

    @op(f"{group}.delete", write=True)
    def delete(book, *, id, version):
        document, _ = _draft(book, side, id, version, "delete")
        c.gncInvoiceBeginEdit(document)
        c.gncInvoiceRemoveEntries(document)
        c.gncInvoiceDestroy(document)
        return {"id": id, "deleted": True}


def _register(side):
    """The same operations for invoices.* and bills.*."""
    group = f"{side.document}s"

    @op(f"{group}.create", write=True)
    def create(book, *, owner_id, lines=(), date_opened=None, number=None, terms_id=UNSET,
               reference="", notes="", printed_note=UNSET, credit_note=False, request_id=None):
        return _create(book, side, owner_id, date_opened, number, terms_id, reference, notes,
                       printed_note, credit_note, list(lines) if lines == () else lines, request_id)

    @op(f"{group}.update", write=True)
    def update(book, *, id, version, date_opened=UNSET, number=UNSET, terms_id=UNSET,
               reference=UNSET, notes=UNSET, printed_note=UNSET, lines=UNSET):
        given = {"date_opened": date_opened, "number": number, "terms_id": terms_id,
                 "reference": reference, "notes": notes, "printed_note": printed_note}
        return _update(book, side, id, version, given, lines)

    @op(f"{group}.duplicate", write=True)
    def duplicate(book, *, id, credit_note=None, date_opened=None, request_id=None):
        return _duplicate(book, side, id, credit_note, date_opened, request_id)

    @op(f"{group}.post", write=True)
    def post(book, *, id, version, date, due_date=None, account_id=None, memo="",
             apply_credit=False):
        return _post(book, side, id, version, date, due_date, account_id, memo, apply_credit)

    @op(f"{group}.apply_credit", write=True)
    def apply_credit(book, *, id, credit_ids=None):
        """Use the owner's unused payments and credit notes. All of them if none are named."""
        return _apply_credit(book, side, id, credit_ids)

    @op(f"{group}.unpost", write=True)
    def unpost(book, *, id, version, confirm_reconciled=False):
        return _unpost(book, side, id, version, confirm_reconciled)


# Quotes

@op("quotes.create", write=True)
def create_quote(book, *, owner_id, lines=(), date_opened=None, number=None, terms_id=UNSET,
                 reference="", notes="", printed_note="", intro="", valid_until=None,
                 request_id=None):
    return _create(book, QUOTE, owner_id, date_opened, number, terms_id, reference, notes,
                   printed_note, False, list(lines) if lines == () else lines, request_id,
                   intro=intro, valid_until=valid_until, answer="open")


@op("quotes.update", write=True)
def update_quote(book, *, id, version, date_opened=UNSET, number=UNSET, terms_id=UNSET,
                 reference=UNSET, notes=UNSET, printed_note=UNSET, intro=UNSET,
                 valid_until=UNSET, lines=UNSET):
    document, _ = _draft(book, QUOTE, id, version, "change")
    answer = nb.get_slot(document, QUOTE_ANSWER)
    if answer != "open":
        raise conflict(f"This quote is {answer}. Open it again before you change it.")
    return _update(book, QUOTE, id, version, {
        "date_opened": date_opened, "number": number, "terms_id": terms_id,
        "reference": reference, "notes": notes, "printed_note": printed_note, "intro": intro,
        "valid_until": valid_until}, lines)


@op("quotes.answer", write=True)
def answer_quote(book, *, id, version, answer):
    """What the customer said. "open" takes an answer back."""
    document, _ = _draft(book, QUOTE, id, version, "change")
    if answer not in ("open", "accepted", "declined"):
        raise invalid("Choose one of: open, accepted, declined.", "answer")
    c.gncInvoiceBeginEdit(document)
    _apply_header(document, {"answer": answer})
    c.gncInvoiceCommitEdit(document)
    return serialize(book, document, QUOTE)


@op("quotes.duplicate", write=True)
def duplicate_quote(book, *, id, date_opened=None, request_id=None):
    source = serialize(book, find_document(book, QUOTE, id), QUOTE)
    day = date_opened or datetime.date.today().isoformat()
    return _create(book, QUOTE, source["owner_id"], day, None, source["terms_id"],
                   source["reference"], source["notes"], source["printed_note"], False,
                   _copied_lines(source, day), request_id, intro=source["intro"], answer="open")


@op("quotes.invoice", write=True)
def invoice_quote(book, *, id, version, date_opened=None, request_id=None):
    """A draft invoice with the lines of a quote, which then counts as accepted."""
    guid = book.request_guid("invoices.create", request_id)
    if guid and (existing := seek(book, guid, c.gncInvoiceLookup)) is not None:
        return serialize(book, existing, CUSTOMER)
    document, source = _draft(book, QUOTE, id, version, "change")
    day = date_opened or datetime.date.today().isoformat()
    made = _create(book, CUSTOMER, source["owner_id"], day, None, source["terms_id"],
                   source["reference"] or f"Quote {source['number']}", source["notes"], UNSET,
                   False, _copied_lines(source, day), request_id, from_quote=id)
    c.gncInvoiceBeginEdit(document)
    _apply_header(document, {"answer": "accepted"})
    c.gncInvoiceCommitEdit(document)
    return made


for _side in (CUSTOMER, VENDOR):
    _register_reading(_side)
    _register(_side)
_register_reading(QUOTE)
