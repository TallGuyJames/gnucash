"""Putting bank statement rows into the book.

Reading files happens elsewhere, in web/importers. Rows arrive here as plain dicts:
    {row, date, amount, description, memo, num, fitid, category}
`amount` uses the engine's sign for the bank account, as banks do: money in is positive.
"""
import datetime
import hashlib
import itertools
import json
from collections import defaultdict

import gnucash

from . import native, native_bank
from .book import commodity_name
from .closing import check_open
from .errors import OpError, invalid
from .ops_accounts import BUSINESS, account_id
from .ops_reconcile import exact, show
from .ops_transactions import _apply_line, _read_lines, split_id
from .registry import op
from .values import parse_amount, parse_date, parse_text

CLOSED_ADVICE = "Skip this row, or open the period again."

NEAR = 4  # days, the desktop importer's limit for "probably the same"
MAX_ROWS = 5000


@op("import.find_account", write=False)
def find_account(book, *, bank_id):
    """The account that the bank's own account number was linked to, here or in the desktop
    program. `bank_id` is a list: bank, branch, account number."""
    wanted = " ".join(bank_id).split()
    for account in book.root.get_descendants() if wanted else ():
        if (account.GetOnlineID() or "").split() == wanted:
            return {"account_id": account_id(account)}
    return {"account_id": None}


def _bank_account(book, id):
    account = book.account(id)
    if not account.GetCommodity().is_currency():
        raise invalid("Statements cannot be imported into a stock or fund account.",
                      "account_id")
    if account.GetPlaceholder() or account.GetType() in BUSINESS:
        raise invalid("Statements cannot be imported into this account.", "account_id")
    return account


def _read_row(account, row):
    """Check the date, amount and texts. Returns a copy with a real date and exact amount."""
    field = f"rows.{row['row']}"
    amount = parse_amount(row["amount"], account.GetCommoditySCU(), f"{field}.amount")
    texts = {key: parse_text(row.get(key), f"{field}.{key}")
             for key in ("description", "memo", "num", "fitid", "category")}
    return row | texts | {"day": parse_date(row["date"], f"{field}.date"),
                          "exact": exact(amount)}


def _check_rows(rows):
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise invalid(f"Import at most {MAX_ROWS} rows at a time.", "rows")
    if len({row["row"] for row in rows}) != len(rows):
        raise invalid("Each row can be sent once.", "rows")


def _other_id(row, online):
    return bool(online and row["fitid"] and online != row["fitid"])


def _find_existing(account, rows, posted, ignore=()):
    """Which rows are already in the book: {row number: (kind, split)}.

    Each split can answer for one row only, so two equal purchases on one day stay two.
    imported  the bank's id, amount and date match, or an earlier import made this split
    changed   the bank's id matches but the amount or date does not. Some banks reuse ids
    same      same amount and day
    near      same amount, a few days apart, or up to that under another bank id
    `posted` maps splits that earlier imports made or matched to the statement's date.
    """
    by_id, by_day = defaultdict(list), defaultdict(list)
    amounts = {row["exact"] for row in rows}
    ids = {row["fitid"] for row in rows if row["fitid"]}
    for split in account.GetSplitList():
        if split.GetReconcile() == "v" or split_id(split) in ignore:
            continue
        online, amount = split.GetOnlineID() or "", exact(split.GetAmount())
        if online not in ids and amount not in amounts:
            continue
        own = split_id(split)
        transaction = split.GetParent()
        day = parse_date(posted[own]) if own in posted else transaction.GetDate().date()
        if online in ids:
            by_id[online].append((split, amount, day))
        if amount in amounts:
            by_day[amount, day].append(
                (split, online, own in posted, transaction.GetDescription() or ""))
    found, used = {}, set()

    def take(row, kind, split):
        used.add(split_id(split))
        found[row["row"]] = (kind, split)

    for equal in (True, False):
        for row in rows:
            if row["row"] in found or not row["fitid"]:
                continue
            for split, amount, day in by_id[row["fitid"]]:
                same = amount == row["exact"] and abs((day - row["day"]).days) <= NEAR
                if same == equal and split_id(split) not in used:
                    take(row, "imported" if equal else "changed", split)
                    break
    # Splits with another bank id come last. They may be other payments, but some banks give
    # the same payment a new id in every download, so a person has to say.
    for other_id, days, same_text in itertools.product(
            (False, True), range(NEAR + 1), (True, False)):
        for row in rows:
            if row["row"] in found:
                continue
            for day in {row["day"] - datetime.timedelta(days),
                        row["day"] + datetime.timedelta(days)}:
                for split, online, known, text in by_day.get((row["exact"], day), ()):
                    if (split_id(split) in used
                            or same_text != (text.casefold() == row["description"].casefold())
                            or other_id != _other_id(row, online)
                            # Without ids, two dates on statements are two payments.
                            or (known and days and not other_id)):
                        continue
                    take(row, "near" if other_id else "imported" if known
                         else "near" if days else "same", split)
                    break
                if row["row"] in found:
                    break
    return found


def _words(row):
    """What the desktop importer learns from: description, memo and day of the week."""
    words = dict.fromkeys(f"{row['description']} {row['memo']}".split(" "))
    words.pop("", None)
    return [row["day"].strftime("%A"), *words]


def _usable(book, account, other):
    return (other is not None and account_id(other) != account_id(account)
            and not other.GetPlaceholder() and other.GetType() not in BUSINESS
            and commodity_name(other.GetCommodity()) == commodity_name(account.GetCommodity()))


def _suggester(book, account):
    names, cache = {}, {}
    for other in book.root.get_descendants():
        if _usable(book, account, other):
            for name in {other.GetName().casefold(), other.get_full_name().casefold()}:
                names[name] = None if name in names else account_id(other)  # not if ambiguous

    def suggest(row):
        words = tuple(_words(row))
        if words not in cache:
            guid = native_bank.suggest_account(account, words)
            learned = guid and book.find_account(guid)
            cache[words] = guid if learned and _usable(book, account, learned) else None
        return cache[words] or names.get(row["category"].casefold())
    return suggest


def _describe(row, kind, split):
    transaction = split.GetParent()
    return {"kind": kind, "split_id": split_id(split),
            "amount": show(exact(split.GetAmount()), split.GetAccount()),
            "other_id": _other_id(row, split.GetOnlineID()),
            "transaction_id": transaction.GetGUID().to_string(),
            "date": transaction.GetDate().date().isoformat(),
            "description": transaction.GetDescription() or ""}


@op("import.prepare", write=False)
def prepare(book, *, id, rows, currency=None, posted=None):
    """For each row: what is already in the book, which account it probably belongs to, and
    any problem that keeps it out, such as an amount the currency cannot hold."""
    account = _bank_account(book, id)
    own = commodity_name(account.GetCommodity())
    if currency and currency != own:
        raise invalid(f"The statement is in {currency} but the account is in {own}.",
                      "account_id")
    _check_rows(rows)
    read, items = [], []
    for row in rows:
        try:
            read.append(_read_row(account, row))
        except OpError as error:
            items.append({"row": row["row"], "suggested_account_id": None, "match": None,
                          "problem": error.message})
    found = _find_existing(account, read, posted or {})
    suggest = _suggester(book, account)
    items += [{"row": row["row"], "suggested_account_id": suggest(row), "problem": None,
               "match": _describe(row, *found[row["row"]]) if row["row"] in found else None}
              for row in read]
    return {"items": sorted(items, key=lambda item: item["row"])}


def _row_guid(draft_id, row):
    """Made from the draft and row, so that confirming twice finds the first result."""
    return hashlib.sha256(json.dumps(["import", draft_id, row]).encode()).hexdigest()[:32]


@op("import.added", write=False)
def added(book, *, draft_id, rows):
    """How many of these rows confirm has added. For when its answer was lost."""
    return {"count": sum(book.find_transaction(_row_guid(draft_id, row)) is not None
                         for row in rows)}


@op("import.confirm", write=True)
def confirm(book, *, id, draft_id, rows, posted=None, bank_id=None, taken=(),
            request_id=None):
    """Add or match every row, or none. Rows also have:
        action      "add" or "match"
        account_id  for "add": the other side
        match_id    the split to match, or for "add" the one the person was shown
    `taken` lists the splits that rows left out of the import were matched to, so that they
    are not taken for these rows.
    """
    account = _bank_account(book, id)
    if not isinstance(draft_id, str) or not draft_id:
        raise invalid("The import has no id.", "draft_id")
    created, new, matches = [], [], []
    splits = {split_id(s): s for s in account.GetSplitList()}

    def own_split(transaction):
        return next((s for s in transaction.GetSplitList() if split_id(s) in splits), None)

    _check_rows(rows)
    for row in [_read_row(account, row) for row in rows]:
        if row["action"] == "match":
            check_open(book, row["day"], f"rows.{row['row']}", CLOSED_ADVICE)
            split = splits.get(row.get("match_id"))
            if split is None or exact(split.GetAmount()) != row["exact"]:
                raise OpError("stale", "A transaction you chose to match has changed.",
                              f"rows.{row['row']}")
            matches.append((row, split))
        elif row["action"] != "add":
            raise invalid("Choose to add or match this row.", f"rows.{row['row']}.action")
        elif earlier := book.find_transaction(_row_guid(draft_id, row["row"])):
            created.append((row, earlier, own_split(earlier)))
        else:
            check_open(book, row["day"], f"rows.{row['row']}", CLOSED_ADVICE)
            new.append(row)
    if len({split_id(split) for _, split in matches}) != len(matches):
        raise invalid("Two rows are matched to the same transaction.", "rows")

    # Someone may have added these since the person looked, for example the same file.
    ignore = set(taken) | {split_id(s) for _, s in matches} | {split_id(s) for _, _, s in created if s}
    shown = {row.get("match_id") for row in new}
    for number, (_, split) in _find_existing(account, new, posted or {}, ignore).items():
        if split_id(split) not in shown:
            raise OpError("stale", "Some of these transactions were added while you were "
                          "reviewing. Check the rows again.", f"rows.{number}")
    currency = account.GetCommodity()
    lines = []
    for row in new:
        value = row["amount"]
        other = value[1:] if value.startswith("-") else "-" + value.removeprefix("+")
        try:
            pair = _read_lines(book, [
                {"account_id": id, "value": value, "memo": row["memo"], "reconcile": "c"},
                {"account_id": row.get("account_id"), "value": other}], currency, {})
        except OpError as error:
            raise invalid(error.message, f"rows.{row['row']}.account_id") from None
        if account_id(pair[1].account) == id:
            raise invalid("Choose a different account from the one on the statement.",
                          f"rows.{row['row']}.account_id")
        lines.append(pair)

    # While an account is being edited, the engine leaves sorting and adding it up to the end.
    # Otherwise it does so after every row. It also writes out what the account has learned.
    editing = list({account_id(a): a for a in
                    [account, *(line.account for pair in lines for line in pair)]}.values())
    for each in editing:
        each.BeginEdit()
    for row, pair in zip(new, lines):
        transaction = gnucash.Transaction(book.qof)
        native.set_guid(transaction, _row_guid(draft_id, row["row"]))
        transaction.BeginEdit()
        transaction.SetCurrency(currency)
        transaction.SetDate(row["day"].day, row["day"].month, row["day"].year)
        transaction.SetDescription(row["description"])
        transaction.SetNum(row["num"])
        for line in pair:
            _apply_line(book, transaction, line)
        split = next(s for s in transaction.GetSplitList()
                     if account_id(s.GetAccount()) == id)
        if row["fitid"]:
            split.SetOnlineID(row["fitid"])
        transaction.CommitEdit()
        created.append((row, transaction, split))
    for row, split in matches:
        transaction = split.GetParent()
        transaction.BeginEdit()
        if row["fitid"] and not split.GetOnlineID():
            split.SetOnlineID(row["fitid"])
        if split.GetReconcile() == "n":
            split.SetReconcile("c")
        transaction.CommitEdit()

    if bank_id and any(bank_id) and not account.GetOnlineID():
        account.SetOnlineID(" ".join(bank_id))
    for row, pair in zip(new, lines):
        native_bank.learn_account(account, _words(row), pair[1].account)
    for row, split in matches:
        others = [s for s in split.GetParent().GetSplitList() if split_id(s) != split_id(split)]
        if len(others) == 1 and _usable(book, account, others[0].GetAccount()):
            native_bank.learn_account(account, _words(row), others[0].GetAccount())
    for each in editing:
        each.CommitEdit()

    def done(row, transaction, split):
        return {"row": row["row"], "transaction_id": transaction.GetGUID().to_string(),
                "split_id": split_id(split) if split else None}
    return {"id": id, "draft_id": draft_id,
            "created": sorted((done(*each) for each in created), key=lambda r: r["row"]),
            "matched": [done(row, split.GetParent(), split) for row, split in matches]}
