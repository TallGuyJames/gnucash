"""Matching an account to a bank statement.

The draft (which splits are ticked) belongs to the API. Here every number comes from the
engine, and finishing or undoing is one operation that is saved whole or not at all.

A statement is known by its date: every split it covered carries that date, so the history
also shows reconciliations made in the desktop program.
"""
import calendar
import datetime
from fractions import Fraction

from gnucash import gnucash_core_c as c

from . import native_bank
from .errors import EngineFault, OpError, conflict, invalid
from .ops_transactions import split_id
from .registry import op
from .values import content_version, format_ratio, parse_amount, parse_date

OPEN = ("n", "c")  # not reconciled, or only cleared; leaves out reconciled, frozen and void
NO_DATE = datetime.date(1970, 1, 2)  # how the engine stores "never", in any time zone
EPOCH = 0
MOST_OPEN = 2000  # auto-clear goes one call deeper for each split, and could run out of stack


def noon(day):
    """The time the engine uses for a plain date, the same day in nearly every time zone."""
    return calendar.timegm((day.year, day.month, day.day, 10, 59, 0))


def exact(numeric):
    num, denom = numeric.num(), numeric.denom()
    return Fraction(num * -denom) if denom < 0 else Fraction(num, denom)


def show(number, account):
    return format_ratio(number.numerator, number.denominator, account.GetCommoditySCU())


def _day(split):
    return split.GetParent().GetDate().date()


def _reconciled_on(split):
    day = split.GetDateReconciled().date()
    return None if day <= NO_DATE else day


def _last_date(account):
    known, last = c.xaccAccountGetReconcileLastDate(account.instance)
    return last.date() if known and last.date() > NO_DATE else None


def _groups(account):
    """{statement date, or None if the split has none: its reconciled splits}"""
    groups = {}
    for split in account.GetSplitList():
        if split.GetReconcile() == "y":
            groups.setdefault(_reconciled_on(split), []).append(split)
    return groups


def _latest(account, groups):
    return max(filter(None, [_last_date(account), *groups]), default=None)


def _iso(day):
    return day.isoformat() if day else None


@op("reconcile.info", write=False)
def info(book, *, id):
    account = book.account(id)
    content = {"id": id, "last_date": _iso(_latest(account, _groups(account))),
               "reconciled_balance": show(exact(account.GetReconciledBalance()), account)}
    return content | {"version": content_version(content)}


def _statement(account, statement_date, ending_balance):
    day = parse_date(statement_date, "statement_date")
    ending = parse_amount(ending_balance, account.GetCommoditySCU(), "ending_balance")
    last = _latest(account, _groups(account))
    if last and day < last:
        raise invalid(f"This account is already reconciled to {last.isoformat()}. "
                      "Use that date or a later one.", "statement_date")
    return day, ending


@op("reconcile.status", write=False)
def status(book, *, id, statement_date, ending_balance, marks=None):
    """Everything that could be on the statement. `marks` says which splits are ticked;
    a split it does not mention is ticked if the book already has it as cleared."""
    account = book.account(id)
    day, ending = _statement(account, statement_date, ending_balance)
    marks = marks or {}
    starting = exact(account.GetReconciledBalance())
    ticked, items = Fraction(0), []
    for split in account.GetSplitList():
        flag = split.GetReconcile()
        if flag not in OPEN or _day(split) > day:
            continue
        own = split_id(split)
        transaction = split.GetParent()
        others = [s for s in transaction.GetSplitList() if split_id(s) != own]
        cleared = marks.get(own, flag == "c")
        amount = exact(split.GetAmount())
        if cleared:
            ticked += amount
        items.append({
            "split_id": own,
            "transaction_id": transaction.GetGUID().to_string(),
            "date": _iso(_day(split)),
            "num": transaction.GetNum() or "",
            "description": transaction.GetDescription() or "",
            "memo": split.GetMemo() or "",
            "transfer_label": others[0].GetAccount().get_full_name() if len(others) == 1
            else "Split transaction" if others else "",
            "amount": show(amount, account),
            "cleared": cleared,
        })
    return {"id": id,
            "last_date": _iso(_latest(account, _groups(account))),
            "statement_date": statement_date,
            "starting_balance": show(starting, account),
            "ending_balance": show(exact(ending), account),
            "cleared_balance": show(starting + ticked, account),
            "difference": show(exact(ending) - starting - ticked, account),
            "items": items}


@op("reconcile.suggest", write=False)
def suggest(book, *, id, statement_date, ending_balance):
    """The one set of splits that reaches the ending balance, found by the engine's
    auto-clear. `split_ids` is null when there is none, or more than one."""
    account = book.account(id)
    day, ending = _statement(account, statement_date, ending_balance)
    cleared, balance = [], exact(account.GetReconciledBalance())
    for split in account.GetSplitList():
        if split.GetReconcile() == "c" and _day(split) <= day:
            cleared.append(split_id(split))
            balance += exact(split.GetAmount())
    if balance == exact(ending):
        return {"split_ids": cleared}
    if sum(s.GetReconcile() == "n" for s in account.GetSplitList()) > MOST_OPEN:
        return {"split_ids": None}
    end = noon(day) + 13 * 3600  # the end of that day; the engine compares times
    found = native_bank.autoclear(account, ending, end, 2.0)
    amounts = {split_id(s): exact(s.GetAmount()) for s in account.GetSplitList()}
    if found is None or balance + sum(amounts[s] for s in found) != exact(ending):
        return {"split_ids": None}
    return {"split_ids": cleared + found}


@op("reconcile.finish", write=True)
def finish(book, *, id, statement_date, ending_balance, split_ids, request_id=None):
    """Mark the splits as reconciled on the statement date. A repeat changes nothing."""
    account = book.account(id)
    day, ending = _statement(account, statement_date, ending_balance)
    if not isinstance(split_ids, list) or not all(isinstance(s, str) for s in split_ids):
        raise invalid("Send the list of ticked transactions.", "split_ids")
    wanted = set(split_ids)
    splits = [s for s in account.GetSplitList() if split_id(s) in wanted]
    balance = exact(account.GetReconciledBalance())
    result = {"id": id, "statement_date": statement_date, "count": len(wanted),
              "ending_balance": show(exact(ending), account)}
    done = all(s.GetReconcile() == "y" and _reconciled_on(s) == day for s in splits)
    if (len(splits) == len(wanted) and done and balance == exact(ending)
            and _last_date(account) == day):
        # Asked again after a lost answer, when nothing is left to tick: say what was done.
        return result | {"count": len(wanted) or len(_groups(account).get(day, ()))}
    if (len(splits) != len(wanted) or any(s.GetReconcile() not in OPEN for s in splits)
            or any(_day(s) > day for s in splits)):
        raise OpError("stale", "Some of the ticked transactions have changed. Check them "
                      "and try again.", "split_ids")
    difference = exact(ending) - balance - sum(exact(s.GetAmount()) for s in splits)
    if difference:
        raise conflict(f"The difference is {show(difference, account)}. It must be zero "
                       "to finish.", "ending_balance")

    account.BeginEdit()
    for split in splits:
        transaction = split.GetParent()
        transaction.BeginEdit()
        split.SetReconcile("y")
        split.SetDateReconciledSecs(noon(day))
        transaction.CommitEdit()
    c.xaccAccountClearReconcilePostpone(account.instance)
    c.xaccAccountSetReconcileLastDate(account.instance, noon(day))
    account.CommitEdit()
    if exact(account.GetReconciledBalance()) != exact(ending):
        raise EngineFault("The reconciled balance is not the statement's balance")
    return result


@op("reconcile.history", write=False)
def history(book, *, id):
    """Newest first. A null date holds splits that were reconciled without one."""
    account = book.account(id)
    groups = _groups(account)
    if (last := _last_date(account)) and last not in groups:
        groups[last] = []  # a statement with nothing on it
    items = []
    frozen = [s for s in account.GetSplitList() if s.GetReconcile() == "f"]
    balance = sum((exact(s.GetAmount()) for s in frozen), Fraction(0))
    for day in sorted(groups, key=lambda d: d or datetime.date.min):
        change = sum((exact(s.GetAmount()) for s in groups[day]), Fraction(0))
        balance += change
        items.append({"statement_date": _iso(day), "count": len(groups[day]),
                      "change": show(change, account),
                      "reconciled_balance": show(balance, account)})
    return {"items": items[::-1], "next_cursor": None}


@op("reconcile.undo", write=True)
def undo(book, *, id, statement_date, version):
    """Take back the latest reconciliation. Its splits become cleared, ready to redo."""
    account = book.account(id)
    if version != info(book, id=id)["version"]:
        raise OpError("stale", "Someone else reconciled this account. Reload it and try "
                      "again.", "version")
    groups = _groups(account)
    last = _latest(account, groups)
    if last is None:
        raise conflict("There is no reconciliation to undo.")
    if parse_date(statement_date, "statement_date") != last:
        raise OpError("stale", f"The latest reconciliation is dated {last.isoformat()}. "
                      "Only that one can be undone.", "statement_date")
    splits = groups.pop(last, [])
    before = max(filter(None, groups), default=None)

    account.BeginEdit()
    for split in splits:
        transaction = split.GetParent()
        transaction.BeginEdit()
        split.SetReconcile("c")
        split.SetDateReconciledSecs(EPOCH)
        transaction.CommitEdit()
    if before:
        c.xaccAccountSetReconcileLastDate(account.instance, noon(before))
    else:
        native_bank.forget_reconcile_date(account)
    account.CommitEdit()
    return info(book, id=id) | {"undone_date": statement_date, "count": len(splits)}
