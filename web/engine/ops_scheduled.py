"""Scheduled transactions. The engine works out the dates and makes the transactions."""
import datetime

from . import native, planning
from .book import commodity_name
from .closing import check_open, closed_through
from .errors import EngineFault, OpError, conflict, invalid, not_found
from .ops_transactions import (_pick_currency, _read_lines, serialize as show_transaction,
                               sort_accounts)
from .registry import op
from .values import (UNSET, check_version, content_version, format_amount, parse_bool,
                     parse_date, parse_text)

# Name -> the engine's period type and how many of them make one step.
FREQUENCIES = {"once": ("once", 1), "daily": ("day", 1), "weekly": ("week", 1),
               "monthly": ("month", 1), "end_of_month": ("end of month", 1),
               "quarterly": ("month", 3), "yearly": ("year", 1)}
WEEKENDS = {"keep": "none", "before": "back", "after": "forward"}
_WEEKEND_NAMES = {engine: name for name, engine in WEEKENDS.items()}
LAST_DAY = 31
YEARS_BACK = 5  # an older start would make thousands of transactions due at once
DAYS_AHEAD = 366


def _today(today):
    return parse_date(today, "today") if today is not None else datetime.date.today()


# Schedules

def _show_schedule(schedule):
    """The engine's recurrences as one of our frequencies, or "custom"."""
    shown = {"frequency": "custom", "interval": 1, "days": None, "weekend": "keep"}
    if len(schedule) == 1:
        kind, multiplier, _, weekend = schedule[0]
        shown["weekend"] = _WEEKEND_NAMES[weekend]
        if (kind, multiplier) == ("month", 3):
            return shown | {"frequency": "quarterly"}
        for name, (engine, _) in FREQUENCIES.items():
            if kind == engine and name != "quarterly":
                return shown | {"frequency": name, "interval": max(multiplier, 1)}
    elif len(schedule) == 2 and all(kind in ("month", "end of month") and multiplier == 1
                                    for kind, multiplier, _, _ in schedule):
        days = [LAST_DAY if kind == "end of month" else datetime.date.fromordinal(start).day
                for kind, _, start, _ in schedule]
        return shown | {"frequency": "twice_monthly", "days": sorted(days),
                        "weekend": _WEEKEND_NAMES[schedule[0][3]]}
    return shown


def _first_on(day, start):
    """First date from `start` on whose day of the month is `day` (28 or less)."""
    if start.day <= day:
        return start.replace(day=day)
    return (start.replace(day=1) + datetime.timedelta(days=32)).replace(day=day)


def _read_schedule(frequency, interval, days, weekend, start):
    if frequency != "twice_monthly" and frequency not in FREQUENCIES:
        raise invalid("Choose how often this happens.", "frequency")
    if not isinstance(interval, int) or isinstance(interval, bool) or not 1 <= interval <= 99:
        raise invalid("Choose a number from 1 to 99.", "interval")
    if interval != 1 and frequency in ("once", "twice_monthly", "quarterly"):
        raise invalid("This cannot be repeated at a longer interval.", "interval")
    if weekend not in WEEKENDS:
        raise invalid("Choose what happens on weekends.", "weekend")
    if weekend != "keep" and frequency in ("once", "daily", "weekly"):
        raise invalid("Weekends can only be avoided for monthly or yearly schedules.",
                      "weekend")
    weekend = WEEKENDS[weekend]
    if frequency == "twice_monthly":
        if (not isinstance(days, list) or len(days) != 2 or days[0] == days[1]
                or not all(isinstance(d, int) and not isinstance(d, bool)
                           and (1 <= d <= 28 or d == LAST_DAY) for d in days)):
            raise invalid("Choose two different days from 1 to 28, or 31 for the last day.",
                          "days")
        return [("end of month", 1, planning.day_number(start), weekend) if day == LAST_DAY
                else ("month", 1, planning.day_number(_first_on(day, start)), weekend)
                for day in sorted(days)]
    if days is not None:
        raise invalid("Days only apply to a twice-monthly schedule.", "days")
    kind, step = FREQUENCIES[frequency]
    return [(kind, step * interval, planning.day_number(start), weekend)]


def _engine_start(start, schedule):
    """Start on the Friday when the first occurrence moves back from a weekend.

    The engine compares the moved date with the start date, so it would drop the first
    occurrence if the start stayed on the weekend.
    """
    if start.weekday() < 5:
        return start
    friday = start - datetime.timedelta(days=start.weekday() - 4)
    weekend_days = [start + datetime.timedelta(days=n) for n in range(7 - start.weekday())]
    for kind, _, first, weekend in schedule:
        if weekend == "back" and any(
                (day + datetime.timedelta(days=1)).day == 1 if kind == "end of month"
                else planning.day_number(day) == first for day in weekend_days):
            return friday
    return start


def _shown_start(raw):
    """The start date as it was entered: undoes _engine_start. For a twice-monthly schedule
    it can be another date in the same weekend that gives the same occurrences."""
    firsts = [first for _, _, first, _ in raw["schedule"]]
    for _, _, first, weekend in raw["schedule"]:
        if weekend == "back" and first and raw["start"] and first == min(firsts):
            day = datetime.date.fromordinal(first)
            if day.weekday() >= 5 and first - (day.weekday() - 4) == raw["start"]:
                return first
    return raw["start"]


# Reading

def _find(book, id):
    for sx in planning.scheduled(book):
        raw = planning.read_scheduled(book, sx)
        if raw["id"] == id:
            return sx, raw
    raise not_found("scheduled transaction")


def _show_splits(book, template):
    """The template's splits, and the reason it cannot be posted, or None."""
    currency = template["currency"]
    names, splits, problem, total = {}, [], None, planning.numeric((0, 1))
    for split in template["splits"]:
        account = book.find_account(split["account"])
        value = None
        if account is None:
            problem = problem or "An account it uses no longer exists."
        else:
            names[commodity_name(account.GetCommodity())] = account.GetCommodity()
            if account.GetPlaceholder():
                problem = problem or f"{account.GetName()} only groups other accounts."
        if split["debit"] is None or split["credit"] is None:
            problem = problem or ("It has an amount that must be worked out each time. "
                                  "Set a fixed amount.")
        else:
            value = planning.numeric(split["debit"]) - planning.numeric(split["credit"])
            total = total + value
        splits.append({"account_id": split["account"],
                       "account_name": account.get_full_name() if account else "",
                       "memo": split["memo"] or "", "action": split["action"] or "",
                       "value": value})
    if len(names) > 1:
        problem = problem or "It mixes currencies, so it needs an exchange rate each time."
    if not problem and total.num():
        problem = "Its splits do not balance."
    if not problem and not splits:
        problem = "It has no splits."
    known = book.commodity(currency) if currency else None
    if known is None or commodity_name(known) not in names:
        known = next(iter(names.values()), None)
    fraction = known.get_fraction() if known else 1
    for split in splits:
        if split["value"] is not None:
            split["value"] = format_amount(split["value"], fraction)
    return splits, commodity_name(known) if known else None, problem


def _serialize(book, raw):
    templates = raw["templates"]
    first = templates[0] if templates else {"description": "", "num": "", "notes": "",
                                            "currency": None, "splits": []}
    splits, currency, problem = _show_splits(book, first)
    if len(templates) > 1:
        problem = "It makes several transactions at once."
    count = raw["count"] or None
    content = {
        "id": raw["id"],
        "name": raw["name"] or "",
        "enabled": bool(raw["enabled"]),
        "start_date": planning.day_text(_shown_start(raw)),
        "end_date": planning.day_text(raw["end"]),
        "count": count,
        **_show_schedule(raw["schedule"]),
        "auto_create": bool(raw["automatic"]),
        "create_days_before": raw["create_days"],
        "remind_days_before": raw["remind_days"],
        "description": first["description"] or "",
        "num": first["num"] or "",
        "notes": first["notes"] or "",
        "currency": currency,
        "splits": splits,
    }
    # Posting an occurrence or renaming an account must not make an open edit stale.
    own = content | {"splits": [{k: v for k, v in s.items() if k != "account_name"}
                                for s in splits], "schedule": raw["schedule"]}
    return content | {
        "version": content_version(own),
        "schedule_text": raw["summary"],
        "last_date": planning.day_text(raw["last"]),
        "next_date": planning.day_text(raw["next"]),
        "remaining": raw["remaining"] if count else None,
        # Why occurrences cannot be posted here. They can still be skipped.
        "problem": problem,
    }


@op("scheduled.list", write=False)
def list_scheduled(book):
    items = [_serialize(book, planning.read_scheduled(book, sx))
             for sx in planning.scheduled(book)]
    items.sort(key=lambda item: (item["next_date"] or "9999", item["name"], item["id"]))
    return {"items": items, "next_cursor": None}


@op("scheduled.get", write=False)
def get(book, *, id):
    return _serialize(book, _find(book, id)[1])


@op("scheduled.preview", write=False)
def preview(book, *, frequency, start_date, interval=1, days=None, weekend="keep",
            end_date=None, count=None, id=None, dates=6):
    """The next dates of a schedule that is not saved yet. With `id`, those that would follow
    what that scheduled transaction has already dealt with."""
    start = parse_date(start_date, "start_date")
    end = parse_date(end_date, "end_date") if end_date is not None else None
    count = _read_count(count)
    raw = _find(book, id)[1] if id is not None else None
    if raw is None or planning.day_number(start) != _shown_start(raw):
        _check_start(start, end, count)
    else:
        _check_end(start, end, count)
    _whole(dates, "dates", 1, 24, "Choose from 1 to 24 dates.")
    schedule = _read_schedule(frequency, interval, days, weekend, start)
    after = planning.day_number(_engine_start(start, schedule)) - 1
    if raw:
        after = max(after, raw["last"])
        if count:
            count = max(count - _done(raw), 0)
            dates = min(dates, count)
    elif count:
        dates = min(dates, count)
    text, found = planning.schedule_dates(schedule, after, dates)
    return {"schedule_text": text, "dates": [
        planning.day_text(day) for day in found if not end or day <= planning.day_number(end)]}


# Changing

def _read_template(book, splits, currency, description, num, notes):
    if isinstance(splits, list):
        splits = [{k: v for k, v in s.items() if k != "id"} if isinstance(s, dict) else s
                  for s in splits]
        if any(isinstance(s, dict) and s.get("reconcile", "n") != "n" for s in splits):
            raise invalid("Scheduled splits cannot be marked as cleared.", "splits")
    currency = _pick_currency(book, currency, splits)
    lines = _read_lines(book, splits, currency, {})
    if len(lines) < 2:
        raise invalid("Add at least two splits.", "splits")
    for index, line in enumerate(lines):
        if commodity_name(line.account.GetCommodity()) != commodity_name(currency):
            raise invalid("All accounts must use the same currency.",
                          f"splits.{index}.account_id")
        if not line.value.num():
            raise invalid("Enter an amount.", f"splits.{index}.value")
    fraction = currency.get_fraction()

    def formulas(value):
        text = format_amount(value.abs(), fraction)
        return (text, None) if value.num() > 0 else (None, text)
    return (description, num, notes, native.pointer(currency),
            [(native.pointer(line.account), *formulas(line.value), line.memo, line.action)
             for line in lines])


def _whole(value, field, low, high, message):
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise invalid(message, field)
    return value


def _check_start(start, end, count):
    oldest = datetime.date.today() - datetime.timedelta(days=366 * YEARS_BACK)
    if start < oldest:
        raise invalid(f"The start date can be at most {YEARS_BACK} years ago.", "start_date")
    _check_end(start, end, count)


def _check_end(start, end, count):
    if end and count:
        raise invalid("Use an end date or a number of times, not both.", "count")
    if end and end < start:
        raise invalid("The end date is before the start date.", "end_date")


def _read_common(name, enabled, auto_create, create_days_before, remind_days_before):
    fields = {}
    if name is not UNSET:
        fields["name"] = parse_text(name, "name", required=True)
    if enabled is not UNSET:
        fields["enabled"] = int(parse_bool(enabled, "enabled"))
    if auto_create is not UNSET:
        fields["automatic"] = int(parse_bool(auto_create, "auto_create"))
        fields["notify"] = 0
    for value, key, field in ((create_days_before, "create_days", "create_days_before"),
                              (remind_days_before, "remind_days", "remind_days_before")):
        if value is not UNSET:
            fields[key] = _whole(value, field, 0, 365, "Choose from 0 to 365 days.")
    return fields


def _done(raw):
    """How many occurrences have been dealt with."""
    return (raw["count"] - raw["remaining"] if raw["count"]
            else max(raw["instances"] - 1, 0))


def _read_count(count):
    return 0 if count is None else _whole(count, "count", 1, 9999,
                                          "Choose a number of times from 1 to 9999.")


@op("scheduled.create", write=True)
def create(book, *, name, frequency, start_date, splits, interval=1, days=None,
           weekend="keep", end_date=None, count=None, enabled=True, auto_create=False,
           create_days_before=0, remind_days_before=0, description="", num="", notes="",
           currency=None, request_id=None):
    guid = book.request_guid("scheduled.create", request_id)
    if guid:
        try:
            return get(book, id=guid)
        except OpError:
            pass
    fields = _read_common(name, enabled, auto_create, create_days_before, remind_days_before)
    start = parse_date(start_date, "start_date")
    end = parse_date(end_date, "end_date") if end_date is not None else None
    count = _read_count(count)
    _check_start(start, end, count)
    schedule = _read_schedule(frequency, interval, days, weekend, start)
    fields |= {"start": planning.day_number(_engine_start(start, schedule)),
               "end": planning.day_number(end), "count": count, "remaining": count,
               "schedule": schedule,
               "template": _read_template(
                   book, splits, currency,
                   parse_text(description, "description") or fields["name"],
                   parse_text(num, "num"), parse_text(notes, "notes"))}
    sx = planning.write_scheduled(book, None, fields, guid)
    return _serialize(book, planning.read_scheduled(book, sx))


@op("scheduled.update", write=True)
def update(book, *, id, version, name=UNSET, frequency=UNSET, interval=UNSET, days=UNSET,
           weekend=UNSET, start_date=UNSET, end_date=UNSET, count=UNSET, enabled=UNSET,
           auto_create=UNSET, create_days_before=UNSET, remind_days_before=UNSET,
           description=UNSET, num=UNSET, notes=UNSET, currency=UNSET, splits=UNSET):
    """Change only the fields supplied. Occurrences already dealt with stay dealt with."""
    sx, raw = _find(book, id)
    before = _serialize(book, raw)
    check_version(version, before["version"])
    fields = _read_common(name, enabled, auto_create, create_days_before, remind_days_before)

    old_start = _shown_start(raw)
    start = datetime.date.fromordinal(old_start) if old_start else None
    if start_date is not UNSET:
        start = parse_date(start_date, "start_date")
    if start is None:
        raise invalid("Choose a start date.", "start_date")
    end = datetime.date.fromordinal(raw["end"]) if raw["end"] else None
    if end_date is not UNSET:
        end = parse_date(end_date, "end_date") if end_date is not None else None
    new_count = raw["count"] if count is UNSET else _read_count(count)
    moved = planning.day_number(start) != old_start
    if moved:
        _check_start(start, end, new_count)
    elif end_date is not UNSET or count is not UNSET:
        _check_end(start, end, new_count)
    if end_date is not UNSET or moved:
        fields["end"] = planning.day_number(end)
    if new_count != raw["count"]:
        done = _done(raw)
        if new_count and new_count < done:
            raise invalid(f"This has already happened {done} times.", "count")
        fields["count"] = new_count
        fields["remaining"] = new_count - done if new_count else 0

    if any(v is not UNSET for v in (frequency, interval, days, weekend)) or moved:
        same = frequency is UNSET or frequency == before["frequency"]
        picked = {"frequency": before["frequency"] if frequency is UNSET else frequency}
        for key, value, default in (("interval", interval, 1), ("days", days, None),
                                    ("weekend", weekend, "keep")):
            picked[key] = value if value is not UNSET else before[key] if same else default
        if picked["frequency"] == "custom":
            raise invalid("This schedule was made in the desktop program. Choose how often "
                          "it happens.", "frequency")
        fields["schedule"] = _read_schedule(**picked, start=start)
        fields["start"] = planning.day_number(_engine_start(start, fields["schedule"]))

    texts = {"description": description, "num": num, "notes": notes}
    if splits is not UNSET or currency is not UNSET \
            or any(v is not UNSET for v in texts.values()):
        if len(raw["templates"]) > 1:
            raise conflict("This makes several transactions at once. Change them in the "
                           "desktop program.")
        if splits is UNSET and any(s["value"] is None for s in before["splits"]):
            raise conflict("This has an amount that must be worked out each time. "
                           "Send new splits with fixed amounts.", "splits")
        fields["template"] = _read_template(
            book, before["splits"] if splits is UNSET else splits,
            before["currency"] if currency is UNSET else currency,
            *(parse_text(before[k] if v is UNSET else v, k) for k, v in texts.items()))
    if fields:
        planning.write_scheduled(book, sx, fields)
    return get(book, id=id)


@op("scheduled.delete", write=True)
def delete(book, *, id, version):
    """Transactions it has already made stay in the book."""
    sx, raw = _find(book, id)
    check_version(version, _serialize(book, raw)["version"])
    planning.delete_scheduled(book, sx)
    return {"id": id, "deleted": True}


# Occurrences

def _occurrences(book, through, today):
    """Every occurrence still to deal with, oldest first."""
    items = []
    for sx, found in planning.instances(book, through):
        if not found:
            continue
        shown = _serialize(book, planning.read_scheduled(book, sx))
        for day, state, number in found:
            due_from = day - shown["create_days_before"]
            items.append({
                "scheduled_id": shown["id"], "name": shown["name"],
                "date": planning.day_text(day), "number": number,
                "due": due_from <= planning.day_number(today),
                "auto_create": shown["auto_create"], "description": shown["description"],
                "currency": shown["currency"], "splits": shown["splits"],
                "problem": shown["problem"]})
    items.sort(key=lambda item: (item["date"], item["name"], item["scheduled_id"]))
    return {"items": items, "next_cursor": None}


@op("scheduled.due", write=False)
def due(book, *, today=None):
    """What there is to post or skip now, and what the engine reminds about."""
    today = _today(today)
    return _occurrences(book, today, today)


@op("scheduled.upcoming", write=False)
def upcoming(book, *, days=30, today=None):
    today = _today(today)
    _whole(days, "days", 0, DAYS_AHEAD, f"Choose from 0 to {DAYS_AHEAD} days.")
    return _occurrences(book, today + datetime.timedelta(days=days), today)


def _run(book, sx, choices):
    """Post or skip the first occurrences of one scheduled transaction."""
    through = max(datetime.date.fromordinal(day) for day, _ in choices)
    result = planning.process(book, sx, through, choices)
    if result is None:
        return None
    made, errors = result
    if errors or len(made) != sum(post for _, post in choices):
        raise EngineFault(f"Scheduled transaction not posted: {errors}")
    for guid in made:
        sort_accounts(book.transaction(guid))
    return made


@op("scheduled.process", write=True)
def process(book, *, items, today=None):
    """Post or skip chosen occurrences: [{scheduled_id, date, action: "post" | "skip"}].

    All or nothing. The engine remembers only the last date it dealt with, so occurrences of
    one scheduled transaction are dealt with in order, without leaving a gap. For the same
    reason one that has been posted or skipped can never be chosen again.
    """
    today = _today(today)
    if not isinstance(items, list) or not 1 <= len(items) <= 1000:
        raise invalid("Choose between 1 and 1000 items.", "items")
    chosen = {}
    for index, item in enumerate(items):
        field = f"items.{index}"
        if not isinstance(item, dict) or item.keys() != {"scheduled_id", "date", "action"}:
            raise invalid("Each item needs a scheduled_id, date and action.", field)
        if item["action"] not in ("post", "skip"):
            raise invalid("Choose post or skip.", f"{field}.action")
        if not isinstance(item["scheduled_id"], str):
            raise invalid("That scheduled transaction does not exist.",
                          f"{field}.scheduled_id")
        day = parse_date(item["date"], f"{field}.date")
        if day > today + datetime.timedelta(days=DAYS_AHEAD):
            raise invalid("That date is too far ahead.", f"{field}.date")
        if item["action"] == "post":
            check_open(book, day, f"{field}.date")
        days = chosen.setdefault(item["scheduled_id"], {})
        if planning.day_number(day) in days:
            raise invalid("The same date is listed twice.", field)
        days[planning.day_number(day)] = item["action"] == "post"

    known = {}
    for sx in planning.scheduled(book):
        shown = _serialize(book, planning.read_scheduled(book, sx))
        known[shown["id"]] = sx, shown
    last = datetime.date.fromordinal(max(max(days) for days in chosen.values()))
    waiting = dict(planning.instances(book, last))
    plan = []
    for id, days in chosen.items():
        if id not in known:
            raise not_found("scheduled transaction")
        sx, shown = known[id]
        if not shown["enabled"]:
            raise conflict(f"{shown['name']} is turned off.")
        found = [day for day, _, _ in waiting.get(sx, [])]
        gone = sorted(days.keys() - set(found))
        if gone:
            raise conflict(f"{shown['name']} on {planning.day_text(gone[0])} has already been "
                           "posted or skipped, or its schedule changed. Reload the list.",
                           "items")
        if found[:len(days)] != sorted(days):
            missed = next(day for day in found if day not in days)
            raise conflict(f"Post or skip {shown['name']} on {planning.day_text(missed)} "
                           "first.", "items")
        if shown["problem"] and any(days.values()):
            raise conflict(f"{shown['name']} cannot be posted. {shown['problem']}", "items")
        plan.append((sx, sorted(days.items())))

    made = []
    for sx, choices in plan:
        result = _run(book, sx, choices)
        if result is None:
            raise EngineFault("The engine's list of occurrences changed during the request")
        made += result
    return {"transactions": [show_transaction(book.transaction(guid)) for guid in made],
            "posted": len(made), "skipped": len(items) - len(made)}


@op("scheduled.run_automatic", write=True)
def run_automatic(book, *, id=None, today=None):
    """Post everything due that is set to post by itself. Safe to call at any time.

    With an id, only that scheduled transaction. The daily job asks for one at a time, so that
    an engine failure on one does not undo the others."""
    today = _today(today)
    only = _find(book, id)[0] if id is not None else None
    made, problems = [], []
    for sx, found in planning.instances(book, today):
        if only is not None and sx != only:
            continue
        days = [(day, True) for day, state, _ in found if state != planning.REMINDER]
        if not days:
            continue
        shown = _serialize(book, planning.read_scheduled(book, sx))
        if not shown["auto_create"]:
            continue
        problem = shown["problem"]
        first, closed = datetime.date.fromordinal(days[0][0]), closed_through(book)
        if not problem and closed and first <= closed:
            problem = (f"It is due on {first}, but the book is closed through {closed}. "
                       "Skip it, or open the period again.")
        if problem:
            problems.append({"scheduled_id": shown["id"], "name": shown["name"],
                             "problem": problem})
            continue
        result = _run(book, sx, days)
        if result is None:
            raise EngineFault("The engine's list of occurrences changed during the request")
        made += result
    return {"transactions": [show_transaction(book.transaction(guid)) for guid in made],
            "posted": len(made), "problems": problems}
