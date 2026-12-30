"""Payments from customers and to vendors, refunds, and undoing them.

A payment is an ordinary transaction plus a place in lots. The part set against a document
sits in that document's lot. The rest waits in a lot of its own and is the owner's credit.
"""
import gnucash
from gnucash import gnucash_core_c as c

from . import native, native_business as nb
from .book import commodity_name
from .business import (SIDES, any_owner, discard_if_empty, document_direction, document_label,
                       document_side, is_posted, lot_balance, lot_document, lot_splits, money,
                       owner_accounts, posting_account, raw, remaining, seek, split_lot)
from .closing import any_closed, check_not_closed, check_open, closed_through
from .errors import conflict, invalid, not_found
from .ops_accounts import BUSINESS
from .ops_owners import open_credits
from .ops_transactions import _after, _confirm, _date_range, _has_reconciled
from .registry import op
from .values import (check_version, content_version, parse_amount, parse_bool, parse_date,
                     parse_limit, parse_text)


def _owner_splits(transaction):
    """(side, owner id, splits) for the receivable or payable part of a payment."""
    for side in SIDES:
        splits = [s for s in transaction.GetSplitList()
                  if s.GetAccount() is not None and s.GetAccount().GetType() == side.account_type
                  and split_lot(s) is not None]
        owner = nb.lot_owner(split_lot(splits[0])) if splits else None
        if owner and owner[0] == side.owner_type:
            return side, owner[1], splits
    return None


def find_payment(book, guid):
    transaction = book.find_transaction(guid)
    if (transaction is None or transaction.GetVoidStatus()
            or transaction.GetTxnType() not in (c.TXN_TYPE_PAYMENT, c.TXN_TYPE_LINK)
            or _owner_splits(transaction) is None):
        raise not_found("payment")
    return transaction


def _unused(side, splits):
    """The part of these splits that no document or refund has used."""
    total, seen = 0, {}
    for split in splits:
        lot = split_lot(split)
        if lot_document(lot) is None:
            seen.setdefault(nb.guid(lot), [lot, 0])[1] += nb.exact(split.GetAmount())
    for lot, own in seen.values():
        left = lot_balance(lot)
        if own * left > 0:
            total += min(abs(own), abs(left))
    return total


def serialize(book, transaction):
    side, owner_id, splits = _owner_splits(transaction)
    link = transaction.GetTxnType() == c.TXN_TYPE_LINK
    account = splits[0].GetAccount()
    fraction = account.GetCommoditySCU()
    received = -side.sign * sum(nb.exact(s.GetAmount()) for s in splits)
    documents = {}
    for split in splits:
        document = lot_document(split_lot(split))
        if document is not None:
            row = documents.setdefault(nb.guid(document), [document, 0])
            row[1] -= document_direction(document, side) * nb.exact(split.GetAmount())
    own = {nb.guid(s) for s in splits}
    others = [s for s in transaction.GetSplitList() if nb.guid(s) not in own]
    transfer = others[0].GetAccount() if others else None
    _, owner = any_owner(book, owner_id)
    amount = (sum(value for _, value in documents.values()) / 2 if link else abs(received))
    content = {
        "id": nb.guid(transaction),
        # "credit" moves a credit note onto a document. No money changes hands.
        "kind": "credit" if link else "refund" if received < 0 else "payment",
        "owner_kind": side.owner,
        "owner_id": owner_id,
        "owner_name": side.get(owner, "Name") or "",
        "date": transaction.GetDate().date().isoformat(),
        "number": transaction.GetNum() or "",
        "memo": splits[0].GetMemo() or "",
        "currency": commodity_name(account.GetCommodity()),
        "amount": money(amount, fraction),
        "posted_account_id": nb.guid(account),
        "account_id": nb.guid(transfer) if transfer else None,
        "account_name": transfer.get_full_name() if transfer else "",
        "transfer_amount": money(abs(sum(nb.exact(s.GetAmount()) for s in others)),
                                 transfer.GetCommoditySCU()) if transfer else None,
        "transfer_currency": commodity_name(transfer.GetCommodity()) if transfer else None,
        "documents": sorted(({"id": guid, "kind": side.document, "label": document_label(d),
                              "amount": money(value, fraction)}
                             for guid, (d, value) in documents.items()),
                            key=lambda row: (row["label"], row["id"])),
        "unused": money(0 if link else _unused(side, splits), fraction),
        "reconciled": _has_reconciled(transaction),
    }
    version = {k: v for k, v in content.items() if k not in ("owner_name", "account_name")}
    return content | {"version": content_version(version)}


@op("payments.get", write=False)
def get(book, *, id):
    return serialize(book, find_payment(book, id))


@op("payments.list", write=False)
def list_payments(book, *, owner_id=None, date_from=None, date_to=None, limit=100, cursor=None):
    """Payments and refunds, newest first."""
    parse_limit(limit)
    first, last = _date_range(date_from, date_to)
    sides = SIDES if owner_id is None else (any_owner(book, owner_id)[0],)
    rows, seen = [], set()
    for side in sides:
        for account in owner_accounts(book, side):
            for split in account.GetSplitList():
                transaction = split.GetParent()
                guid = nb.guid(transaction)
                if guid in seen or transaction.GetTxnType() != c.TXN_TYPE_PAYMENT:
                    continue
                seen.add(guid)
                day = transaction.GetDate().date()
                if (first and day < first) or (last and day > last):
                    continue
                part = None if transaction.GetVoidStatus() else _owner_splits(transaction)
                if part and owner_id in (None, part[1]):
                    rows.append((day, transaction.GetDateEntered(), guid, transaction))
    rows.sort(key=lambda row: row[:3], reverse=True)
    items, next_cursor = [], None
    for *_, transaction in _after(rows, cursor, lambda row: row[2]):
        if len(items) == limit:
            next_cursor = items[-1]["id"]
            break
        items.append(serialize(book, transaction))
    return {"items": items, "next_cursor": next_cursor}


# Making a payment

def _read_documents(book, side, owner_id, documents, refund):
    """[(document, amount asked for or None)]"""
    if not isinstance(documents, list) or len(documents) > 200:
        raise invalid("Send a list of at most 200 documents.", "documents")
    found, used = [], set()
    for index, given in enumerate(documents):
        at = f"documents.{index}"
        if not isinstance(given, dict) or given.keys() - {"id", "amount"}:
            raise invalid("Each document needs an id, and may have an amount.", at)
        document = seek(book, given.get("id"), c.gncInvoiceLookup)
        if document is None or document_side(document) != side \
                or nb.invoice_owner(document)[1] != owner_id:
            raise invalid(f"That document does not belong to this {side.owner}.", f"{at}.id")
        if given["id"] in used:
            raise invalid("That document is listed twice.", f"{at}.id")
        used.add(given["id"])
        if not is_posted(document):
            raise invalid("Post the document before paying it.", f"{at}.id")
        if c.gncInvoiceGetIsCreditNote(document) != refund:
            raise invalid("Only a credit note can be refunded." if refund else
                          "A credit note cannot be paid. Record a refund, or use the credit "
                          "on another document.", f"{at}.id")
        left = remaining(document, side)
        if left <= 0:
            raise invalid("That document is already settled.", f"{at}.id")
        amount = given.get("amount")
        if amount is not None:
            fraction = c.gnc_commodity_get_fraction(c.gncInvoiceGetCurrency(document))
            amount = nb.exact(parse_amount(amount, fraction, f"{at}.amount"))
            if amount <= 0:
                raise invalid("Enter an amount above zero.", f"{at}.amount")
            if amount > left:
                raise invalid(f"Only {money(left, fraction)} is left on this document.",
                              f"{at}.amount")
        found.append((document, amount))
    return found


def _plan(documents, side, amount):
    """Fixed amounts first, then the rest in the order given. [(document, amount)]"""
    left = amount - sum(asked for _, asked in documents if asked is not None)
    if left < 0:
        raise invalid("The documents add up to more than the payment.", "amount")
    plan = []
    for document, asked in documents:
        take = asked
        if asked is None:
            take = min(left, remaining(document, side))
            left -= take
            if not take:
                raise invalid("The payment is too small to reach every document chosen.",
                              "amount")
        plan.append((document, take))
    return plan


@op("payments.create", write=True)
def create(book, *, owner_id, date, amount, account_id, documents=(), posted_account_id=None,
           refund=False, transfer_amount=None, memo="", number="", request_id=None):
    """Money received from a customer or paid to a vendor; the reverse with `refund`.

    Whatever the documents do not use stays as credit. A refund without documents gives back
    such credit.
    """
    guid = book.request_guid("payments.create", request_id)
    if guid and (existing := book.find_transaction(guid)):
        return serialize(book, existing)
    side, owner = any_owner(book, owner_id)
    parse_bool(refund, "refund")
    day = parse_date(date)
    check_open(book, day)
    memo, number = parse_text(memo, "memo"), parse_text(number, "number", limit=100)
    chosen = _read_documents(book, side, owner_id, list(documents)
                             if isinstance(documents, tuple) else documents, refund)
    accounts = {nb.guid(c.gncInvoiceGetPostedAcc(d)) for d, _ in chosen}
    if posted_account_id is not None:
        accounts.add(posted_account_id)
    if len(accounts) > 1:
        raise invalid("These documents are in different accounts. Pay them separately.",
                      "documents")
    currency = c.gnc_commodity_get_mnemonic(side.get(owner, "Currency"))
    posted = posting_account(book, side, accounts.pop() if accounts else None, currency,
                             "posted_account_id")
    amount = nb.exact(parse_amount(amount, posted.GetCommoditySCU(), "amount"))
    if amount <= 0:
        raise invalid("Enter an amount above zero.", "amount")

    transfer = book.account(account_id, "account_id")
    if transfer.GetPlaceholder() or transfer.GetType() in BUSINESS:
        raise invalid("Choose the account the money moved through.", "account_id")
    if not transfer.GetCommodity().is_currency():
        raise invalid("Choose an account that holds money.", "account_id")
    rate, other = 1, commodity_name(transfer.GetCommodity())
    if transfer_amount is not None:
        moved = nb.exact(parse_amount(transfer_amount, transfer.GetCommoditySCU(),
                                      "transfer_amount"))
        if moved <= 0 or (other == currency and moved != amount):
            raise invalid("Enter the amount that moved, above zero. In the same currency it "
                          "must match the payment.", "transfer_amount")
        rate = moved / amount
    elif other != currency:
        raise invalid(f"Enter the amount in {other} too.", "transfer_amount")

    plan = _plan(chosen, side, amount)
    credits = []
    if refund and not plan:
        credits = [(credit, lot) for credit, lot in open_credits(book, side, owner_id)
                   if credit["kind"] == "payment"
                   and credit["account_id"] == nb.guid(posted)]
        available = sum(abs(lot_balance(lot)) for _, lot in credits)
        if amount > available:
            raise invalid("Only {} of unused payments can be refunded.".format(
                money(available, posted.GetCommoditySCU())), "amount")
        # A refund takes a payment out of the unused payments in the aging of its own date.
        credits = [(credit, lot) for credit, lot in credits
                   if not any_closed(book, lot_splits(lot))]
        if amount > sum(abs(lot_balance(lot)) for _, lot in credits):
            raise conflict("This would refund a payment from the closed period, through "
                           f"{closed_through(book)}. Open the period to refund it.", "amount")
    elif refund and sum(take for _, take in plan) != amount:
        raise invalid("A refund cannot be more than the credit notes it pays out.", "amount")

    transaction = gnucash.Transaction(book.qof)
    if guid:
        native.set_guid(transaction, guid)
    direction = -side.sign if refund else side.sign
    nb.create_payment(side.owner_type, owner, transaction, posted, transfer,
                      direction * amount, rate, day, memo, number)
    _, _, splits = _owner_splits(transaction)
    lot = split_lot(splits[0])
    for document, take in plan:
        split = lot_splits(lot)[0]
        if abs(nb.exact(split.GetAmount())) > take:
            c.gncOwnerReduceSplitTo(split.instance, raw(gnucash.GncNumeric(
                (-direction * take).numerator, take.denominator)))
        c.gnc_lot_add_split(c.gncInvoiceGetPostedLot(document), split.instance)
    for _, credit in credits:
        if not lot_balance(lot):
            break
        nb.offset_lots(side.owner_type, owner, lot, credit)
    discard_if_empty([lot])
    return serialize(book, transaction)


# Undoing

def _check_editable(book, transaction, confirm_reconciled):
    if transaction.GetReadOnly():
        raise conflict(f"This payment cannot be changed: {transaction.GetReadOnly()}")
    check_not_closed(book, transaction)
    _confirm(confirm_reconciled, _has_reconciled(transaction))


@op("payments.delete", write=True)
def delete(book, *, id, version, confirm_reconciled=False):
    """Remove a payment, refund or use of a credit note. Its documents are open again."""
    transaction = find_payment(book, id)
    now = serialize(book, transaction)
    check_version(version, now["version"])
    _check_editable(book, transaction, confirm_reconciled)
    _, _, splits = _owner_splits(transaction)
    lots = {nb.guid(split_lot(s)): split_lot(s) for s in splits}
    if now["kind"] == "payment":
        for split in splits:
            lot = split_lot(split)
            own = nb.exact(split.GetAmount())
            if lot_document(lot) is None and any(
                    nb.exact(s.GetAmount()) * own < 0 for s in lot_splits(lot)):
                raise conflict("Part of this payment was refunded. Undo the refund first.")
    if now["kind"] == "refund" and any(lot_document(lot) is None
                                       and any_closed(book, lot_splits(lot))
                                       for lot in lots.values()):
        raise conflict("This refunded a payment from the closed period, through "
                       f"{closed_through(book)}. Open the period to undo it.")
    transaction.Destroy()
    discard_if_empty(lots.values())
    return {"id": id, "deleted": True}


@op("payments.unapply", write=True)
def unapply(book, *, id, version, document_id):
    """Take a payment off one document and keep it as credit. The money is not touched."""
    transaction = find_payment(book, id)
    now = serialize(book, transaction)
    check_version(version, now["version"])
    if now["kind"] == "credit":
        raise conflict("Undo this use of the credit note instead.")
    if now["kind"] == "refund":
        # Nothing could use a refund that is set against nothing, and the credit note would
        # look unused although its money has gone.
        raise conflict("Undo the refund instead.")
    if document_id not in {d["id"] for d in now["documents"]}:
        raise invalid("This payment is not on that document.", "document_id")
    if transaction.GetReadOnly():
        raise conflict("This payment can no longer be changed.")
    check_not_closed(book, transaction)
    side, owner_id, splits = _owner_splits(transaction)
    _, owner = any_owner(book, owner_id)
    moving = [s for s in splits if nb.guid(lot_document(split_lot(s))) == document_id]
    lot = next((split_lot(s) for s in splits if lot_document(split_lot(s)) is None
                and lot_balance(split_lot(s)) * nb.exact(s.GetAmount()) > 0), None)
    if lot is None:
        lot = c.gnc_lot_new(book.qof.instance)
        c.gncOwnerAttachToLot(owner, lot)
    for split in moving:
        c.gnc_lot_add_split(lot, split.instance)
    nb.merge_splits(lot)
    return serialize(book, transaction)
