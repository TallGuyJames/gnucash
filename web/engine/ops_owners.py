"""Customers and vendors: records, balances, open items, activity and aging."""
import datetime

import gnucash
from gnucash import gnucash_core_c as c

from . import native, native_business as nb
from .book import commodity_name
from .business import (CUSTOMER, VENDOR, day_of, due_day, find_all, find_owner, find_tax_table,
                       find_terms, lot_balance, lot_document, lot_splits, lots_of, money,
                       original_tax_table, original_terms, owner_accounts, owner_lots,
                       parse_number, raw, seek, split_day, summary)
from .errors import conflict, invalid
from .ops_transactions import _after, _search
from .registry import op
from .values import (check_version, content_version, parse_amount, parse_bool, parse_date,
                     parse_limit, parse_text)

ADDRESS = {"name": "Name", "line1": "Addr1", "line2": "Addr2", "line3": "Addr3",
           "line4": "Addr4", "phone": "Phone", "fax": "Fax", "email": "Email"}
FIELDS = {"name", "number", "currency", "address", "notes", "active", "terms_id",
          "tax_table_id", "tax_included"}
CUSTOMER_FIELDS = {"shipping_address", "discount", "credit_limit"}
BUCKETS = ("current", "days_1_30", "days_31_60", "days_61_90", "over_90")
_TAX_INCLUDED = {c.GNC_TAXINCLUDED_YES: True, c.GNC_TAXINCLUDED_NO: False,
                 c.GNC_TAXINCLUDED_USEGLOBAL: None}


def _address(address):
    return {field: getattr(c, f"gncAddressGet{name}")(address) or ""
            for field, name in ADDRESS.items()}


def _content(side, owner):
    get = lambda name: side.get(owner, name)  # noqa: E731
    terms = original_terms(get("Terms"))
    table = original_tax_table(get("TaxTable")) if get("TaxTableOverride") else None
    content = {
        "id": nb.guid(owner),
        "number": get("ID") or "",
        "name": get("Name") or "",
        "active": get("Active"),
        "currency": c.gnc_commodity_get_mnemonic(get("Currency")),
        "address": _address(get("Addr")),
        "notes": get("Notes") or "",
        "terms_id": nb.guid(terms),
        # None means the book's usual tax table, and prices without tax.
        "tax_table_id": nb.guid(table),
        "tax_included": _TAX_INCLUDED.get(get("TaxIncluded")),
    }
    if side.is_customer:
        content |= {
            "shipping_address": _address(get("ShipAddr")),
            "discount": money(nb.exact(get("Discount"))),
            "credit_limit": money(nb.exact(get("Credit")),
                                  c.gnc_commodity_get_fraction(get("Currency"))),
        }
    return content


def _unused(book, side):
    """{owner GUID: money received or paid that no document has used yet}."""
    totals = {}
    for account in owner_accounts(book, side):
        for lot in lots_of(account):
            if not c.gnc_lot_is_closed(lot) and lot_document(lot) is None:
                owner = nb.lot_owner(lot)
                if owner:
                    totals[owner[1]] = totals.get(owner[1], 0) - side.sign * lot_balance(lot)
    return totals


def serialize(book, side, owner, unused=None):
    content = _content(side, owner)
    version = content_version(content)
    fraction = c.gnc_commodity_get_fraction(side.get(owner, "Currency"))
    # The engine's balance: open documents, less open credit notes.
    balance = side.sign * nb.exact(c.gncOwnerGetBalanceInCurrency(owner, None))
    unused = (_unused(book, side) if unused is None else unused).get(content["id"], 0)
    return content | {"balance": money(balance, fraction),
                      "unused_credit": money(unused, fraction), "version": version}


def new_number(taken, next_number):
    """The next number from the engine's counter that nobody has typed in by hand."""
    while (number := next_number()) in taken:
        pass
    return number


def _numbers(book, side):
    return {side.get(o, "ID"): nb.guid(o) for o in find_all(book, side.prefix)}


def _read_address(given, field):
    if not isinstance(given, dict) or given.keys() - ADDRESS.keys():
        raise invalid("The address has a field that is not known.", field)
    return {key: parse_text(value, f"{field}.{key}") for key, value in given.items()}


def _read(book, side, own_id, given):
    """Check the supplied fields. Returns {field: checked value}. Changes nothing."""
    unknown = given.keys() - FIELDS - (CUSTOMER_FIELDS if side.is_customer else set())
    if unknown:
        raise invalid(f"Unknown field: {sorted(unknown)[0]}.")
    out = {}
    for field, value in given.items():
        if field == "name":
            value = parse_text(value, field, required=True)
        elif field == "notes":
            value = parse_text(value, field)
        elif field == "number":
            value = parse_text(value, field, required=True, limit=100)
            if _numbers(book, side).get(value, own_id) != own_id:
                raise conflict(f"Another {side.owner} already has that number.", field)
        elif field == "active":
            parse_bool(value, field)
        elif field == "currency":
            value = book.currency(value, field)
        elif field in ("address", "shipping_address"):
            value = _read_address(value, field)
        elif field == "terms_id":
            value = None if value is None else original_terms(find_terms(book, value, field))
        elif field == "tax_table_id":
            value = None if value is None else original_tax_table(
                find_tax_table(book, value, field))
        elif field == "tax_included":
            if value is not None:
                parse_bool(value, field)
            value = next(key for key, meaning in _TAX_INCLUDED.items() if meaning is value)
        elif field == "discount":
            value = parse_number(value, field)
            if not 0 <= nb.exact(value) <= 100:
                raise invalid("Enter a percentage from 0 to 100.", field)
        elif field == "credit_limit":
            value = parse_amount(value, 100, field)
            if value.num() < 0:
                raise invalid("This cannot be negative.", field)
        out[field] = value
    return out


def _apply(side, owner, values):
    for field, value in values.items():
        if field in ("address", "shipping_address"):
            address = side.get(owner, "Addr" if field == "address" else "ShipAddr")
            for key, text in value.items():
                getattr(c, f"gncAddressSet{ADDRESS[key]}")(address, text)
            nb.mark_changed(owner)
        elif field == "terms_id":
            side.set(owner, "Terms", value)
        elif field == "tax_table_id":
            side.set(owner, "TaxTable", value)
            side.set(owner, "TaxTableOverride", value is not None)
        elif field in ("discount", "credit_limit"):
            side.set(owner, "Discount" if field == "discount" else "Credit", raw(value))
        elif field == "currency":
            side.set(owner, "Currency", value.instance)
        else:
            side.set(owner, {"number": "ID", "name": "Name", "notes": "Notes",
                             "active": "Active", "tax_included": "TaxIncluded"}[field], value)


def has_history(book, side, owner_id):
    return (any(nb.invoice_owner(d) == (side.owner_type, owner_id)
                for d in find_all(book, "gncInvoice"))
            or bool(owner_lots(book, side, owner_id)))


def _create(book, side, given, request_id):
    guid = book.request_guid(f"{side.owner}s.create", request_id)
    lookup = getattr(c, f"{side.prefix}Lookup")
    if guid and (existing := seek(book, guid, lookup)) is not None:
        return serialize(book, side, existing)
    given = {key: value for key, value in given.items()
             if not (key in ("currency", "number") and value is None)}
    given.setdefault("currency", commodity_name(book.default_currency()))
    values = _read(book, side, None, given)
    if "number" not in values:
        values["number"] = new_number(_numbers(book, side), lambda: getattr(
            c, f"{side.prefix}NextID")(book.qof.instance))

    owner = getattr(c, f"{side.prefix}Create")(book.qof.instance)
    if guid:
        native.set_guid(owner, guid)
    getattr(c, f"{side.prefix}BeginEdit")(owner)
    _apply(side, owner, values)
    getattr(c, f"{side.prefix}CommitEdit")(owner)
    return serialize(book, side, owner)


def _update(book, side, id, version, given):
    owner = find_owner(book, side, id)
    check_version(version, content_version(_content(side, owner)))
    values = _read(book, side, id, given)
    if "currency" in values:
        now = c.gnc_commodity_get_mnemonic(side.get(owner, "Currency"))
        if commodity_name(values["currency"]) == now:
            del values["currency"]
        elif has_history(book, side, id):
            raise conflict(f"This {side.owner} already has documents or payments, so the "
                           "currency cannot change.", "currency")
    getattr(c, f"{side.prefix}BeginEdit")(owner)
    _apply(side, owner, values)
    getattr(c, f"{side.prefix}CommitEdit")(owner)
    return serialize(book, side, owner)


def _list(book, side, text, active, limit, cursor):
    parse_limit(limit)
    text = parse_text(text, "text", limit=200).casefold()
    if active is not None:
        parse_bool(active, "active")
    rows = []
    for owner in find_all(book, side.prefix):
        if active is not None and side.get(owner, "Active") != active:
            continue
        address = side.get(owner, "Addr")
        words = (side.get(owner, "Name"), side.get(owner, "ID"), c.gncAddressGetName(address),
                 c.gncAddressGetEmail(address), c.gncAddressGetPhone(address))
        if text and not any(text in (word or "").casefold() for word in words):
            continue
        rows.append(((side.get(owner, "Name") or "").casefold(), nb.guid(owner), owner))
    rows.sort(key=lambda row: row[:2])
    unused, items, next_cursor = _unused(book, side), [], None
    for _, _, owner in _after(rows, cursor, lambda row: row[1]):
        if len(items) == limit:
            next_cursor = items[-1]["id"]
            break
        items.append(serialize(book, side, owner, unused))
    return {"items": items, "next_cursor": next_cursor}


# Open items and activity

def open_credits(book, side, owner_id):
    """Money and credit notes a new document could use, oldest first."""
    found = []
    for account, lot in owner_lots(book, side, owner_id):
        available = -side.sign * lot_balance(lot)
        if available <= 0:
            continue
        document = lot_document(lot)
        fraction = account.GetCommoditySCU()
        if document is not None:
            day, kind = c.gncInvoiceGetDatePosted(document).date(), "credit_note"
            id, number = nb.guid(document), c.gncInvoiceGetID(document) or ""
        else:
            split = min((s for s in lot_splits(lot) if side.sign * nb.exact(s.GetAmount()) < 0),
                        key=split_day)
            transaction, kind = split.GetParent(), "payment"
            day, id = split_day(split), nb.guid(transaction)
            number = transaction.GetNum() or ""
        found.append((day, {"kind": kind, "id": id, "number": number, "date": day.isoformat(),
                            "account_id": nb.guid(account),
                            "available": money(available, fraction)}, lot))
    found.sort(key=lambda row: (row[0], row[1]["id"]))
    return [(credit, lot) for _, credit, lot in found]


def _open_items(book, side, id):
    owner = find_owner(book, side, id)
    documents = [lot_document(lot) for _, lot in owner_lots(book, side, id)
                 if lot_document(lot) is not None and not c.gnc_lot_is_closed(lot)]
    documents = [d for d in documents if not c.gncInvoiceGetIsCreditNote(d)]
    documents.sort(key=lambda d: (due_day(d), c.gncInvoiceGetID(d) or ""))
    return {"owner": serialize(book, side, owner),
            "documents": [summary(d, side) for d in documents],
            "credits": [credit for credit, _ in open_credits(book, side, id)]}


def _activity(book, side, id, limit, cursor):
    """Everything that changed what is owed, newest first, with a running balance."""
    parse_limit(limit)
    owner = find_owner(book, side, id)
    fraction = c.gnc_commodity_get_fraction(side.get(owner, "Currency"))
    found = {}
    for _, lot in owner_lots(book, side, id):
        for split in lot_splits(lot):
            transaction = split.GetParent()
            row = found.setdefault(nb.guid(transaction), [transaction, 0, None])
            row[1] += side.sign * nb.exact(split.GetAmount())
            document = lot_document(lot)
            if (document is not None and nb.guid(c.gncInvoiceGetPostedTxn(document))
                    == nb.guid(transaction)):
                row[2] = document
    ordered = sorted(found.items(), key=lambda item: (
        item[1][0].GetDate().date(), item[1][2] is None, item[1][0].GetDateEntered(), item[0]))
    rows, balance = [], 0
    for guid, (transaction, amount, document) in ordered:
        if document is None and not amount:
            continue  # credit moved between documents: nothing owed has changed
        balance += amount
        if document is not None:
            kind = "credit_note" if c.gncInvoiceGetIsCreditNote(document) else side.document
        else:
            kind = "payment" if amount < 0 else "refund"
        rows.append({
            "kind": kind,
            "id": nb.guid(document) if document is not None else guid,
            "transaction_id": guid,
            "date": transaction.GetDate().date().isoformat(),
            "due_date": day_of(c.gncInvoiceGetDateDue(document))
            if document is not None else None,
            "number": (c.gncInvoiceGetID(document) if document is not None
                       else transaction.GetNum()) or "",
            "amount": money(amount, fraction),
            "running_balance": money(balance, fraction),
        })
    rows = list(_after(reversed(rows), cursor, lambda row: row["transaction_id"]))
    more = rows[limit - 1]["transaction_id"] if len(rows) > limit else None
    return {"items": rows[:limit], "next_cursor": more}


# Paid straight from the bank

_MONEY = (c.ACCT_TYPE_BANK, c.ACCT_TYPE_CASH, c.ACCT_TYPE_CREDIT)
_BUSINESS_KINDS = (c.TXN_TYPE_INVOICE, c.TXN_TYPE_PAYMENT, c.TXN_TYPE_LINK)


def _direct(book, side, id, limit, cursor):
    """Money that moved under this exact name without a bill or an invoice, newest first, with
    a total for every calendar year. Only the name connects them: nothing is stored."""
    parse_limit(limit)
    owner = find_owner(book, side, id)
    name, currency = side.get(owner, "Name").strip(), side.get(owner, "Currency")
    fraction, seen, rows, years = c.gnc_commodity_get_fraction(currency), set(), [], {}
    for split in reversed(_search(book, name, None, None, None, None, None)):
        transaction = c.xaccSplitGetParent(split)
        if transaction is None or int(transaction) in seen:
            continue
        seen.add(int(transaction))
        transaction = gnucash.Transaction(instance=transaction)
        if ((transaction.GetDescription() or "").strip().casefold() != name.casefold()
                or transaction.GetTxnType() in _BUSINESS_KINDS or book.is_template(transaction.instance)
                or commodity_name(transaction.GetCurrency()) != c.gnc_commodity_get_mnemonic(currency)):
            continue
        money_splits, others = [], []
        for part in transaction.GetSplitList():
            (money_splits if part.GetAccount().GetType() in _MONEY else others).append(part)
        amount = side.sign * sum(nb.exact(s.GetValue()) for s in money_splits)
        if not amount:
            continue
        day = transaction.GetDate().date()
        years[day.year] = years.get(day.year, 0) + amount
        rows.append({
            "transaction_id": nb.guid(transaction), "date": day.isoformat(),
            "number": transaction.GetNum() or "",
            "memo": next((s.GetMemo() for s in others + money_splits if s.GetMemo()), ""),
            "accounts": list(dict.fromkeys(s.GetAccount().get_full_name() for s in others)),
            "amount": money(amount, fraction)})
    rows = list(_after(rows, cursor, lambda row: row["transaction_id"]))
    more = rows[limit - 1]["transaction_id"] if len(rows) > limit else None
    return {"items": rows[:limit], "next_cursor": more,
            "years": [{"year": year, "total": money(total, fraction)}
                      for year, total in sorted(years.items(), reverse=True)]}


# Aging

def _aging(book, side, date, based_on, owner_id):
    """What each owner owes, by age, from the engine's lots as they stood on a date."""
    day = datetime.date.today() if date is None else parse_date(date)
    if based_on not in ("due", "posted"):
        raise invalid("Count from the due date or the posted date.", "based_on")
    if owner_id is not None:
        find_owner(book, side, owner_id, "owner_id")
    currencies = {}
    for account in owner_accounts(book, side):
        code = commodity_name(account.GetCommodity())
        group = currencies.setdefault(code, {"owners": {}, "unlinked": 0,
                                             "fraction": account.GetCommoditySCU()})
        in_lots = 0
        for lot in lots_of(account):
            owner = nb.lot_owner(lot)
            if owner is None or owner[0] != side.owner_type:
                continue
            amount = side.sign * sum(nb.exact(s.GetAmount()) for s in lot_splits(lot)
                                     if split_day(s) <= day)
            in_lots += amount
            if not amount:
                continue
            row = group["owners"].setdefault(owner[1], dict.fromkeys((*BUCKETS, "credit"), 0))
            document = lot_document(lot)
            # A payment can be older than its document. Until then it is money held for them.
            if (document is None or c.gncInvoiceGetIsCreditNote(document)
                    or c.gncInvoiceGetDatePosted(document).date() > day):
                row["credit"] += amount
                continue
            start = (due_day(document) if based_on == "due"
                     else c.gncInvoiceGetDatePosted(document).date())
            late = (day - start).days
            row[BUCKETS[0 if late <= 0 else min(4, (late + 29) // 30)]] += amount
        # Amounts typed straight into the account, or for employees, belong to nobody here.
        group["unlinked"] += side.sign * nb.exact(
            account.GetBalanceAsOfDate(nb.day_time(day) + 12 * 3600)) - in_lots
    result = []
    for code, group in sorted(currencies.items()):
        shown = [(guid, row) for guid, row in group["owners"].items()
                 if owner_id in (None, guid)]
        if not shown and (owner_id or not group["unlinked"]):
            continue
        style = lambda row: {key: money(value, group["fraction"])  # noqa: E731
                             for key, value in (row | {"total": sum(row.values())}).items()}
        owners = [{"owner_id": guid, "owner_name": side.get(find_owner(book, side, guid),
                                                            "Name") or ""} | style(row)
                  for guid, row in shown]
        owners.sort(key=lambda row: (row["owner_name"].casefold(), row["owner_id"]))
        totals = {key: sum(row[key] for _, row in shown) for key in (*BUCKETS, "credit")}
        entry = {"currency": code, "owners": owners, "totals": style(totals)}
        if owner_id is None:
            entry["unlinked"] = money(group["unlinked"], group["fraction"])
        result.append(entry)
    return {"date": day.isoformat(), "based_on": based_on, "currencies": result}


def _register(side):
    """The same operations for customers.* and vendors.*."""
    group = f"{side.owner}s"

    @op(f"{group}.list", write=False)
    def list_owners(book, *, text=None, active=None, limit=100, cursor=None):
        return _list(book, side, text, active, limit, cursor)

    @op(f"{group}.get", write=False)
    def get(book, *, id):
        return serialize(book, side, find_owner(book, side, id))

    @op(f"{group}.create", write=True)
    def create(book, *, name, request_id=None, **fields):
        return _create(book, side, {"name": name} | fields, request_id)

    @op(f"{group}.update", write=True)
    def update(book, *, id, version, **fields):
        return _update(book, side, id, version, fields)

    @op(f"{group}.open_items", write=False)
    def open_items(book, *, id):
        return _open_items(book, side, id)

    @op(f"{group}.activity", write=False)
    def activity(book, *, id, limit=100, cursor=None):
        return _activity(book, side, id, limit, cursor)

    @op(f"{group}.direct", write=False)
    def direct(book, *, id, limit=100, cursor=None):
        return _direct(book, side, id, limit, cursor)

    @op(f"{group}.aging", write=False)
    def aging(book, *, date=None, based_on="due", owner_id=None):
        return _aging(book, side, date, based_on, owner_id)


for _side in (CUSTOMER, VENDOR):
    _register(_side)
