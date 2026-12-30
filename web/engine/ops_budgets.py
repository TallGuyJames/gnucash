"""Budgets. Amounts keep the engine's signs: income is negative, like account balances."""
import datetime

from gnucash import gnucash_core_c as c

from . import planning
from .errors import OpError, conflict, invalid, not_found
from .ops_accounts import SECURITIES, account_id
from .registry import op
from .values import (UNSET, check_version, content_version, format_amount, parse_amount,
                     parse_date, parse_text)

FREQUENCIES = {"monthly": ("month", 1), "quarterly": ("month", 3), "yearly": ("year", 1)}
FLOWS = (c.ACCT_TYPE_INCOME, c.ACCT_TYPE_EXPENSE)
MOST_PERIODS = 60
MOST_AMOUNTS = 5000


def _summary(raw):
    kind, multiplier, _, _ = raw["recurrence"]
    content = {
        "id": raw["id"], "name": raw["name"], "description": raw["description"],
        "frequency": next((name for name, step in FREQUENCIES.items()
                           if step == (kind, multiplier)), "custom"),
        "start_date": planning.day_text(raw["starts"][0]),
        "end_date": planning.day_text(raw["starts"][-1] - 1),
        "periods": len(raw["starts"]) - 1,
    }
    return content | {"version": content_version(
        content | {"amounts": sorted(raw["amounts"]), "recurrence": raw["recurrence"]})}


def _periods(raw):
    starts = raw["starts"]
    return [{"start": planning.day_text(first), "end": planning.day_text(after - 1)}
            for first, after in zip(starts, starts[1:])]


def _serialize(book, budget):
    raw = planning.read_budget(budget)
    shown = _summary(raw)
    rows = {}
    for guid, period, amount in raw["amounts"]:
        row = rows.setdefault(guid, [None] * shown["periods"])
        row[period] = format_amount(planning.numeric(amount),
                                    book.account(guid).GetCommoditySCU())
    return shown | {
        "period_dates": _periods(raw),
        "amounts": [{"account_id": guid, "account_name": book.account(guid).get_full_name(),
                     "amounts": amounts} for guid, amounts in rows.items()]}


def _find(book, id):
    for budget in planning.budgets(book):
        if planning.read_budget(budget)["id"] == id:
            return budget
    raise not_found("budget")


def _changing(book, id, version):
    budget = _find(book, id)
    check_version(version, _summary(planning.read_budget(budget))["version"])
    return budget


@op("budgets.list", write=False)
def list_budgets(book):
    items = [_summary(planning.read_budget(b)) for b in planning.budgets(book)]
    items.sort(key=lambda b: (b["name"].casefold(), b["id"]))
    return {"items": items, "next_cursor": None}


@op("budgets.get", write=False)
def get(book, *, id):
    return _serialize(book, _find(book, id))


def _check_name(book, name, own_id=None):
    name = parse_text(name, "name", required=True)
    for budget in planning.budgets(book):
        raw = planning.read_budget(budget)
        if raw["name"] == name and raw["id"] != own_id:
            raise conflict("There is already a budget with that name.", "name")
    return name


def _check_recurrence(frequency, start_date):
    if frequency not in FREQUENCIES:
        raise invalid("Choose monthly, quarterly or yearly.", "frequency")
    start = parse_date(start_date, "start_date")
    if start.day > 28:
        raise invalid("Start on a day from 1 to 28.", "start_date")
    return (*FREQUENCIES[frequency], planning.day_number(start), "none")


def _check_periods(periods):
    if (not isinstance(periods, int) or isinstance(periods, bool)
            or not 1 <= periods <= MOST_PERIODS):
        raise invalid(f"Choose from 1 to {MOST_PERIODS} periods.", "periods")
    return periods


@op("budgets.create", write=True)
def create(book, *, name, start_date, frequency="monthly", periods=12, description="",
           request_id=None):
    guid = book.request_guid("budgets.create", request_id)
    if guid:
        try:
            return get(book, id=guid)
        except OpError:
            pass
    fields = {"name": _check_name(book, name),
              "description": parse_text(description, "description"),
              "recurrence": _check_recurrence(frequency, start_date),
              "periods": _check_periods(periods)}
    return _serialize(book, planning.write_budget(book, None, fields, guid=guid))


@op("budgets.copy", write=True)
def copy(book, *, id, name, request_id=None):
    guid = book.request_guid("budgets.copy", request_id)
    if guid:
        try:
            return get(book, id=guid)
        except OpError:
            pass
    source = _find(book, id)
    fields = {"name": _check_name(book, name)}
    return _serialize(book, planning.write_budget(book, None, fields, source, guid))


@op("budgets.update", write=True)
def update(book, *, id, version, name=UNSET, description=UNSET, start_date=UNSET,
           frequency=UNSET, periods=UNSET):
    """Change only the fields supplied. Amounts stay with their period number; fewer
    periods drop the amounts of the last ones."""
    budget = _changing(book, id, version)
    before = _summary(planning.read_budget(budget))
    fields = {}
    if name is not UNSET:
        fields["name"] = _check_name(book, name, id)
    if description is not UNSET:
        fields["description"] = parse_text(description, "description")
    if start_date is not UNSET or frequency is not UNSET:
        fields["recurrence"] = _check_recurrence(
            before["frequency"] if frequency is UNSET else frequency,
            before["start_date"] if start_date is UNSET else start_date)
    if periods is not UNSET:
        fields["periods"] = _check_periods(periods)
    if fields:
        planning.write_budget(book, budget, fields)
    return _serialize(book, budget)


@op("budgets.delete", write=True)
def delete(book, *, id, version):
    planning.delete_budget(_changing(book, id, version))
    return {"id": id, "deleted": True}


def _budgeted_account(book, id, field):
    account = book.account(id, field)
    if account.GetType() in SECURITIES:
        raise invalid("Accounts that hold shares cannot be budgeted.", field)
    if account.GetType() == c.ACCT_TYPE_TRADING:
        raise invalid("GnuCash fills in trading accounts itself.", field)
    return account


@op("budgets.set_amounts", write=True)
def set_amounts(book, *, id, version, amounts):
    """Set some amounts: [{account_id, period, amount}]. Periods count from 0. An amount of
    None clears it, so that the accounts inside are added up instead."""
    budget = _changing(book, id, version)
    periods = len(planning.read_budget(budget)["starts"]) - 1
    if not isinstance(amounts, list) or not 1 <= len(amounts) <= MOST_AMOUNTS:
        raise invalid(f"Send between 1 and {MOST_AMOUNTS} amounts.", "amounts")
    changes, seen = [], set()
    for index, given in enumerate(amounts):
        field = f"amounts.{index}"
        if not isinstance(given, dict) or given.keys() != {"account_id", "period", "amount"}:
            raise invalid("Each amount needs an account_id, period and amount.", field)
        account = _budgeted_account(book, given["account_id"], f"{field}.account_id")
        period = given["period"]
        if not isinstance(period, int) or isinstance(period, bool) \
                or not 0 <= period < periods:
            raise invalid("That period is not in this budget.", f"{field}.period")
        if (given["account_id"], period) in seen:
            raise invalid("The same amount is listed twice.", field)
        seen.add((given["account_id"], period))
        value = given["amount"]
        if value is not None:
            value = planning.pair(parse_amount(value, account.GetCommoditySCU(),
                                               f"{field}.amount"))
        changes.append((planning.address(account), period, value))
    planning.write_budget(book, budget, {"amounts": changes})
    return _serialize(book, budget)


def _year_before(day):
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


@op("budgets.fill", write=True)
def fill(book, *, id, version, from_date=None, account_ids=None):
    """Replace the budget of some accounts with what really happened in them.

    The first period takes the period that starts on `from_date`, by default a year before
    the budget, and so on. Without account_ids: every income and expense account with
    activity in that time. As in the engine's reports, an account's figure includes the
    accounts inside it.
    """
    budget = _changing(book, id, version)
    raw = planning.read_budget(budget)
    first = datetime.date.fromordinal(raw["starts"][0])
    start = _year_before(first) if from_date is None else parse_date(from_date, "from_date")
    if start.day > 28:
        raise invalid("Start on a day from 1 to 28.", "from_date")
    if account_ids is None:
        accounts = [a for a in book.root.get_descendants_sorted()
                    if a.GetType() in (c.ACCT_TYPE_INCOME, c.ACCT_TYPE_EXPENSE)
                    and not a.GetPlaceholder() and (a.GetSplitList() or not a.n_children())]
    else:
        if not isinstance(account_ids, list) or not 1 <= len(account_ids) <= 1000:
            raise invalid("Choose between 1 and 1000 accounts.", "account_ids")
        accounts = [_budgeted_account(book, guid, f"account_ids.{index}")
                    for index, guid in enumerate(account_ids)]
    changes = []
    for account in accounts:
        found = planning.budget_history(budget, account, start)
        if account_ids is None and not any(num for num, _ in found):
            continue
        changes += [(planning.address(account), period, value)
                    for period, value in enumerate(found)]
    if not changes:
        raise conflict("There is no activity in that time to copy.", "from_date")
    planning.write_budget(book, budget, {"amounts": changes})
    return _serialize(book, budget)


@op("budgets.report", write=False)
def report(book, *, id):
    """Budget against actual figures, for accounts with either.

    Each figure includes the accounts inside. Budgeted amounts are added up from those only
    where the account has no amount of its own. Closing entries do not count. `totals` has
    all income and expenses together, for each currency.
    """
    budget = _find(book, id)
    raw = planning.read_budget(budget)
    zero = planning.numeric((0, 1))
    rows, totals = [], {}
    for account in book.root.get_descendants_sorted():
        if account.GetType() in SECURITIES or account.GetType() == c.ACCT_TYPE_TRADING:
            continue
        compared = planning.compare_budget(budget, account)
        flows = account.GetType() in FLOWS
        if not (any(planned is not None for planned, _ in compared)
                or flows and any(actual[0] for _, actual in compared)):
            continue
        fraction = account.GetCommoditySCU()

        def show(value):
            return format_amount(value.convert(
                fraction, c.GNC_HOW_RND_ROUND_HALF_UP), fraction)
        parent = account.get_parent()
        currency = account.GetCommodity().get_mnemonic()
        top = flows and (parent.is_root() or parent.GetType() not in FLOWS)
        sums = totals.setdefault(currency, [[zero, zero] for _ in compared]) if top else None
        cells, planned_total, actual_total = [], None, zero
        for index, (planned, actual) in enumerate(compared):
            actual = planning.numeric(actual)
            actual_total = actual_total + actual
            if planned is not None:
                planned = planning.numeric(planned)
                planned_total = (planned_total or zero) + planned
            if top:
                sums[index][0] = sums[index][0] + (planned or zero)
                sums[index][1] = sums[index][1] + actual
            cells.append(_cell(planned, actual, show))
        rows.append({
            "account_id": account_id(account), "account_name": account.get_full_name(),
            "name": account.GetName(),
            "parent_id": None if parent.is_root() else account_id(parent),
            "type": c.xaccAccountTypeEnumAsString(account.GetType()),
            "currency": currency,
            "periods": cells, "total": _cell(planned_total, actual_total, show)})
    return _summary(raw) | {"period_dates": _periods(raw), "items": rows,
                            "totals": [_total(book, *each) for each in totals.items()],
                            "next_cursor": None}


def _total(book, currency, sums):
    """All income and expenses in one currency."""
    fraction = book.currency(currency).get_fraction()
    zero = planning.numeric((0, 1))

    def show(value):
        return format_amount(value.convert(fraction, c.GNC_HOW_RND_ROUND_HALF_UP), fraction)
    return {"currency": currency, "periods": [_cell(*pair, show) for pair in sums],
            "total": _cell(sum((p for p, _ in sums), zero), sum((a for _, a in sums), zero),
                           show)}


def _cell(planned, actual, show):
    """`difference` is what is left of the budget."""
    return {"budget": None if planned is None else show(planned), "actual": show(actual),
            "difference": None if planned is None else show(planned - actual)}
