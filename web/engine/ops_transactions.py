from dataclasses import dataclass
import datetime

import gnucash
from gnucash import GncNumeric, gnucash_core_c as c

from . import native
from .book import commodity_name
from .errors import OpError, conflict, invalid
from .ops_accounts import BUSINESS, SECURITIES, account_id
from .registry import op
from .values import (MAX_UNITS, UNSET, check_version, content_version, format_amount, parse_amount,
                     parse_bool, parse_date, parse_decimal, parse_limit, parse_text)

CLOSED_THROUGH = "gncweb-closed-through"  # where the book keeps the date
RECONCILED = ("y", "f")  # reconciled, or frozen into a closed period


def split_id(split):
    return split.GetGUID().to_string()


def _serialize_split(split, fraction):
    account = split.GetAccount()
    return {
        "id": split_id(split),
        "account_id": account_id(account) if account else None,
        "account_name": account.get_full_name() if account else "",
        "memo": split.GetMemo() or "",
        "action": split.GetAction() or "",
        "value": format_amount(split.GetValue(), fraction),
        "amount": format_amount(split.GetAmount(),
                                account.GetCommoditySCU() if account else 1),
        "reconcile": split.GetReconcile(),
    }


def serialize(transaction):
    currency = transaction.GetCurrency()
    fraction = currency.get_fraction()
    void = bool(transaction.GetVoidStatus())
    content = {
        "id": transaction.GetGUID().to_string(),
        "date": transaction.GetDate().date().isoformat(),
        "num": transaction.GetNum() or "",
        "description": transaction.GetDescription() or "",
        "notes": transaction.GetNotes() or "",
        "currency": commodity_name(currency),
        "splits": [_serialize_split(s, fraction) for s in transaction.GetSplitList()],
        "void": void,
        "void_reason": (transaction.GetVoidReason() or "") if void else None,
        # Why the engine will not let this be edited, for example a posted invoice.
        "read_only_reason": transaction.GetReadOnly() or None,
    }
    # Renaming an account must not make open edits of its transactions stale, and neither
    # must a restart, after which the engine may list the splits in another order.
    own = content | {"splits": sorted(({k: v for k, v in s.items() if k != "account_name"}
                                       for s in content["splits"]), key=lambda s: s["id"])}
    return content | {"version": content_version(own)}


@op("transactions.get", write=False)
def get(book, *, id):
    return serialize(book.transaction(id))


@dataclass
class _Line:
    """A split as requested, fully checked, not yet applied."""
    account: gnucash.Account
    value: GncNumeric
    amount: GncNumeric
    memo: str
    action: str
    reconcile: str
    split: gnucash.Split = None  # the existing split, when editing


def _read_lines(book, splits, currency, existing):
    """Check requested splits and that they balance. Changes nothing."""
    if not isinstance(splits, list) or not splits or len(splits) > 1000:
        raise invalid("A transaction needs between 1 and 1000 splits.", "splits")
    fraction = currency.get_fraction()
    lines, total, moved, used = [], 0, 0, set()
    for index, given in enumerate(splits):
        field = f"splits.{index}"
        if not isinstance(given, dict):
            raise invalid("Each split must be an object.", field)
        # account_name is accepted so that a fetched transaction can be sent back.
        extra = given.keys() - {"id", "account_id", "account_name", "value", "amount",
                                "memo", "action", "reconcile"}
        if extra:
            raise invalid(f"Unknown split field: {sorted(map(str, extra))[0]}.", field)
        old = None
        if given.get("id") is not None:
            old = existing.get(given["id"]) if isinstance(given["id"], str) else None
            if old is None or given["id"] in used:
                raise invalid("That split is not part of this transaction.", f"{field}.id")
            used.add(given["id"])
        account = book.account(given.get("account_id"), f"{field}.account_id")
        same_account = old is not None and account_id(old.GetAccount()) == account_id(account)
        if not same_account:
            if account.GetPlaceholder():
                raise invalid(f"{account.GetName()} only groups other accounts. "
                              "Choose one inside it.", f"{field}.account_id")
            if account.GetType() in BUSINESS:
                raise invalid("Use an invoice, bill or payment to change this account.",
                              f"{field}.account_id")
            if account.GetType() == c.ACCT_TYPE_TRADING:
                raise invalid("GnuCash fills in trading accounts itself.",
                              f"{field}.account_id")
        value = parse_amount(given.get("value"), fraction, f"{field}.value")
        commodity = account.GetCommodity()
        same_currency = commodity_name(commodity) == commodity_name(currency)
        if given.get("amount") is None:
            if not same_currency:
                raise invalid(f"Enter the amount in {commodity_name(commodity)} too.",
                              f"{field}.amount")
            amount = parse_amount(given["value"], account.GetCommoditySCU(),
                                  f"{field}.amount")
        else:
            amount = parse_amount(given["amount"], account.GetCommoditySCU(),
                                  f"{field}.amount")
            if same_currency and not amount.equal(value):
                raise invalid("The amount and value must match in the same currency.",
                              f"{field}.amount")
        if amount.num() * value.num() < 0:
            raise invalid("The amount and value must have the same sign.",
                          f"{field}.amount")
        before = old.GetReconcile() if old else "n"
        reconcile = given.get("reconcile", before)
        if reconcile != before and reconcile not in ("n", "c"):
            raise invalid("Reconcile this split from the reconcile page.",
                          f"{field}.reconcile")
        lines.append(_Line(account, value, amount,
                           parse_text(given.get("memo"), f"{field}.memo"),
                           parse_text(given.get("action"), f"{field}.action"),
                           reconcile, old))
        total += value.num()  # every value has the currency's own denominator
        moved += abs(value.num())
    if moved >= 2 * MAX_UNITS:  # the engine would run out of digits while adding them up
        raise invalid("The amounts are too large together.", "splits")
    if total:
        off_by = format_amount(GncNumeric(total, fraction), fraction)
        raise invalid(f"The splits do not balance. They are off by {off_by}.", "splits")
    return lines


def _apply_line(book, transaction, line):
    split = line.split
    if split is None:
        split = gnucash.Split(book.qof)
        split.SetParent(transaction)
    if line.split is None or account_id(split.GetAccount()) != account_id(line.account):
        split.SetAccount(line.account)
    # Setting an unchanged number would still rewrite how it is stored.
    if line.split is None or not split.GetValue().equal(line.value):
        split.SetValue(line.value)
    if line.split is None or not split.GetAmount().equal(line.amount):
        split.SetAmount(line.amount)
    if (split.GetMemo() or "") != line.memo:
        split.SetMemo(line.memo)
    if (split.GetAction() or "") != line.action:
        split.SetAction(line.action)
    if split.GetReconcile() != line.reconcile:
        split.SetReconcile(line.reconcile)


def sort_accounts(transaction):
    """The engine files a new split before it knows when the transaction was entered."""
    for split in transaction.GetSplitList():
        native.sort_splits(split.GetAccount())


def _pick_currency(book, currency, splits):
    if currency is not None:
        return book.currency(currency)
    for given in splits if isinstance(splits, list) else ():
        account = isinstance(given, dict) and given.get("account_id")
        found = book.find_account(account) if account else None
        if found and found.GetCommodity().is_currency():
            return found.GetCommodity()
    return book.default_currency()


@op("transactions.create", write=True)
def create(book, *, date, splits, description="", num="", notes="", currency=None,
           request_id=None):
    guid = book.request_guid("transactions.create", request_id)
    if guid and (existing := book.find_transaction(guid)):
        return serialize(existing)
    date = parse_date(date)
    check_open(book, date)
    currency = _pick_currency(book, currency, splits)
    lines = _read_lines(book, splits, currency, {})
    texts = [parse_text(v, f) for v, f in
             ((description, "description"), (num, "num"), (notes, "notes"))]

    transaction = gnucash.Transaction(book.qof)
    if guid:
        native.set_guid(transaction, guid)
    transaction.BeginEdit()
    transaction.SetCurrency(currency)
    transaction.SetDate(date.day, date.month, date.year)
    transaction.SetDescription(texts[0])
    transaction.SetNum(texts[1])
    if texts[2]:
        transaction.SetNotes(texts[2])
    for line in lines:
        _apply_line(book, transaction, line)
    transaction.CommitEdit()
    sort_accounts(transaction)
    return serialize(transaction)


def closed_through(book):
    """The last closed day, or None: our own setting, or GnuCash's "Day Threshold for
    Read-Only Transactions", which moves along with today. The later one counts."""
    own = native.get_book_text(book.qof, CLOSED_THROUGH)
    days = c.qof_book_get_num_days_autoreadonly(book.qof.instance)
    ends = [datetime.date.fromisoformat(own)] if own else []
    if days > 0:
        ends.append(datetime.date.today() - datetime.timedelta(days + 1))
    return max(ends, default=None)


def check_open(book, date, field="date"):
    """Refuse to enter anything on a day in a closed period."""
    last = closed_through(book)
    if last and date <= last:
        raise conflict(f"The book is closed through {last}. Use a later date.", field)


def check_not_closed(book, transaction):
    """Refuse to change what is in a closed period."""
    last = closed_through(book)
    if last and transaction.GetDate().date() <= last:
        raise conflict(f"This cannot be changed. The book is closed through {last}.")


def _check_editable(book, transaction):
    if transaction.GetVoidStatus():
        raise conflict("This transaction is void. Restore it first.")
    if transaction.GetTxnType() in (c.TXN_TYPE_INVOICE, c.TXN_TYPE_PAYMENT,
                                    c.TXN_TYPE_LINK):
        raise conflict("This belongs to an invoice, bill or payment. Change it there.")
    if transaction.GetReadOnly():
        raise conflict(f"This transaction cannot be changed: {transaction.GetReadOnly()}")
    check_not_closed(book, transaction)


def _confirm(confirm_reconciled, touched):
    parse_bool(confirm_reconciled, "confirm_reconciled")
    if touched and not confirm_reconciled:
        raise conflict("This changes a reconciled split. Confirm to continue.",
                       "confirm_reconciled")


def _check_shares(transaction, deleting=False):
    """Refuse changes that would leave recorded gains wrong.

    Sales are matched with the shares held at the time, and the engine does not match them
    again after a change. It does remove the gain of a sale that is deleted.
    """
    for split in transaction.GetSplitList():
        if split.GetAccount().GetType() not in SECURITIES:
            continue
        if c.xaccSplitGetGainsSourceSplit(split.instance):
            raise conflict("This is the gain of a sale. Change or delete the sale instead.")
        is_stock_split = c.xaccSplitIsStockSplit(split.instance)
        amount, lot = split.GetAmount().num(), split.GetLot()
        if not amount or not (lot or is_stock_split or split.GetAccount().HasStockSplit()):
            continue
        siblings = split.GetAccount().GetSplitList()
        place = [split_id(s) for s in siblings].index(split_id(split))
        later = [s for s in siblings[place + 1:]
                 if s.GetParent().GetGUID().to_string()
                 != transaction.GetGUID().to_string()]
        if amount > 0 and not is_stock_split:
            matched = lot and any(
                c.xaccSplitGetAmount(s).num < 0
                for s in c.gnc_lot_get_split_list(getattr(lot, "instance", lot)))
            if matched or any(c.xaccSplitIsStockSplit(s.instance) for s in later):
                raise conflict("Some of these shares were sold or split later. Delete the "
                               "later sales and stock splits first.")
        elif lot or is_stock_split:
            if not deleting:
                raise conflict("Delete this and enter it again to change its shares, "
                               "amounts or date.")
            if any(c.xaccSplitIsStockSplit(s.instance)
                   or s.GetAmount().num() < 0 and s.GetLot() for s in later):
                raise conflict("Delete the later sales and stock splits first.")


def _changes_money(lines, removed):
    return bool(removed) or any(
        line.split is None or account_id(line.split.GetAccount()) != account_id(line.account)
        or not line.split.GetValue().equal(line.value)
        or not line.split.GetAmount().equal(line.amount) for line in lines)


def _has_reconciled(transaction):
    return any(s.GetReconcile() in RECONCILED for s in transaction.GetSplitList())


@op("transactions.update", write=True)
def update(book, *, id, version, date=UNSET, description=UNSET, num=UNSET, notes=UNSET,
           splits=UNSET, confirm_reconciled=False):
    """Change only the fields supplied. `splits`, if given, is the complete new list:
    keep a split by its id, leave one out to remove it, omit the id to add one."""
    transaction = book.transaction(id)
    check_version(version, serialize(transaction)["version"])
    _check_editable(book, transaction)
    if date is not UNSET:
        date = parse_date(date)
        check_open(book, date)
    texts = [v if v is UNSET else parse_text(v, f) for v, f in
             ((description, "description"), (num, "num"), (notes, "notes"))]
    lines, removed, touched = [], [], False
    if splits is not UNSET:
        existing = {split_id(s): s for s in transaction.GetSplitList()}
        lines = _read_lines(book, splits, transaction.GetCurrency(), existing)
        kept = {split_id(line.split) for line in lines if line.split}
        removed = [s for guid, s in existing.items() if guid not in kept]
        touched = any(s.GetReconcile() in RECONCILED for s in removed)
        for line in lines:
            old = line.split
            if old is None or old.GetReconcile() not in RECONCILED:
                continue
            if (account_id(old.GetAccount()) != account_id(line.account)
                    or not old.GetValue().equal(line.value)
                    or not old.GetAmount().equal(line.amount)):
                touched = True
                line.reconcile = "n"  # it no longer matches the statement
            touched = touched or line.reconcile != old.GetReconcile()
    if _changes_money(lines, removed) or (
            date is not UNSET and date != transaction.GetDate().date()):
        _check_shares(transaction)
    _confirm(confirm_reconciled, touched)

    transaction.BeginEdit()
    if date is not UNSET and date != transaction.GetDate().date():
        transaction.SetDate(date.day, date.month, date.year)
    if texts[0] is not UNSET:
        transaction.SetDescription(texts[0])
    if texts[1] is not UNSET:
        transaction.SetNum(texts[1])
    if texts[2] is not UNSET and texts[2] != (transaction.GetNotes() or ""):
        transaction.SetNotes(texts[2])
    for split in removed:
        split.Destroy()
    for line in lines:
        _apply_line(book, transaction, line)
    transaction.CommitEdit()
    sort_accounts(transaction)
    return serialize(transaction)


@op("transactions.delete", write=True)
def delete(book, *, id, version, confirm_reconciled=False):
    transaction = book.transaction(id)
    check_version(version, serialize(transaction)["version"])
    _check_editable(book, transaction)
    _check_shares(transaction, deleting=True)
    _confirm(confirm_reconciled, _has_reconciled(transaction))
    transaction.Destroy()
    return {"id": id, "deleted": True}


@op("transactions.void", write=True)
def void(book, *, id, version, reason, confirm_reconciled=False):
    transaction = book.transaction(id)
    check_version(version, serialize(transaction)["version"])
    _check_editable(book, transaction)
    _check_shares(transaction)
    reason = parse_text(reason, "reason", required=True)
    _confirm(confirm_reconciled, _has_reconciled(transaction))
    transaction.Void(reason)
    sort_accounts(transaction)
    return serialize(transaction)


@op("transactions.unvoid", write=True)
def unvoid(book, *, id, version):
    """Restores the amounts. Splits come back as not reconciled."""
    transaction = book.transaction(id)
    check_version(version, serialize(transaction)["version"])
    if not transaction.GetVoidStatus():
        raise conflict("This transaction is not void.")
    check_not_closed(book, transaction)
    transaction.Unvoid()
    sort_accounts(transaction)
    return serialize(transaction)


def _date_range(date_from, date_to):
    return (date_from and parse_date(date_from, "date_from"),
            date_to and parse_date(date_to, "date_to"))


def _after(items, cursor, key):
    """Skip up to and including the item the cursor names."""
    if cursor is None:
        return items
    items = iter(items)
    if any(key(item) == cursor for item in items):
        return items
    raise OpError("stale", "The list changed. Start again from the first page.", "cursor")


@op("accounts.register", write=False)
def register(book, *, account_id, limit=100, cursor=None, date_from=None, date_to=None,
             order="desc"):
    """Rows of one account with the engine's running balance. Newest first by default."""
    account = book.account(account_id)
    parse_limit(limit)
    if order not in ("asc", "desc"):
        raise invalid("Order must be asc or desc.", "order")
    first, last = _date_range(date_from, date_to)
    fraction = account.GetCommoditySCU()
    splits = account.GetSplitList()
    if order == "desc":
        splits.reverse()
    items, next_cursor = [], None
    for split in _after(splits, cursor, split_id):
        transaction = split.GetParent()
        if first or last:
            day = transaction.GetDate().date()
            if (first and day < first) or (last and day > last):
                continue
        if len(items) == limit:
            next_cursor = items[-1]["split_id"]
            break
        shown = serialize(transaction)
        own_id = split_id(split)
        others = [s["account_name"] for s in shown["splits"] if s["id"] != own_id]
        items.append({
            "transaction": shown,
            "split_id": own_id,
            "amount": format_amount(split.GetAmount(), fraction),
            "running_balance": format_amount(split.GetBalance(), fraction),
            "transfer_label": others[0] if len(others) == 1
            else "Split transaction" if others else "",
        })
    return {"items": items, "next_cursor": next_cursor}


def _search(book, text, first, last, low, high, account):
    """Matching splits as raw pointers in the engine's order, oldest first."""
    query = gnucash.Query()
    try:
        query.search_for("Split")
        # The "or" terms go in first, so that each later "and" covers all of them.
        if text:
            for path in (["trans", "desc"], ["trans", "num"], ["trans", "notes"], ["memo"]):
                query.add_term(path, gnucash.QueryStringPredicate(
                    c.QOF_COMPARE_CONTAINS, text, c.QOF_STRING_MATCH_CASEINSENSITIVE,
                    False), c.QOF_QUERY_OR)
        query.set_book(book.qof)  # an "and" term too
        for day, how in ((first, c.QOF_COMPARE_GTE), (last, c.QOF_COMPARE_LTE)):
            if day:
                query.add_term(["trans", "date-posted"], gnucash.QueryDatePredicate(
                    how, c.QOF_DATE_MATCH_DAY,
                    datetime.datetime(day.year, day.month, day.day, 10, 59)),
                    c.QOF_QUERY_AND)
        for bound, how in ((low, c.QOF_COMPARE_GTE), (high, c.QOF_COMPARE_LTE)):
            if bound:
                query.add_term(["value"], gnucash.QueryNumericPredicate(
                    how, c.QOF_NUMERIC_MATCH_ANY, bound), c.QOF_QUERY_AND)
        if account:
            query.add_guid_match(["account", "guid"], account.GetGUID(), c.QOF_QUERY_AND)
        return query.run()
    finally:
        query.destroy()


@op("transactions.list", write=False)
def list_transactions(book, *, text=None, date_from=None, date_to=None, amount_min=None,
                      amount_max=None, account_id=None, limit=100, cursor=None):
    """Newest first. Amounts are compared without their sign. When several filters are
    given, one split has to match them all."""
    parse_limit(limit)
    text = parse_text(text, "text", limit=200)
    first, last = _date_range(date_from, date_to)
    low = amount_min and parse_decimal(amount_min, "amount_min").abs()
    high = amount_max and parse_decimal(amount_max, "amount_max").abs()
    account = book.account(account_id, "account_id") if account_id else None

    def unique():
        seen = set()
        for split in reversed(_search(book, text, first, last, low, high, account)):
            transaction = c.xaccSplitGetParent(split)
            if transaction is not None and (key := int(transaction)) not in seen:
                seen.add(key)
                yield transaction

    items, next_cursor = [], None
    rows = _after(unique(), cursor,
                  lambda t: gnucash.Transaction(instance=t).GetGUID().to_string())
    for transaction in rows:
        if book.is_template(transaction):
            continue
        if len(items) == limit:
            next_cursor = items[-1]["id"]
            break
        items.append(serialize(gnucash.Transaction(instance=transaction)))
    return {"items": items, "next_cursor": next_cursor}
