"""The reports the app offers, and the only options each one accepts.

Option ids are ours. The names GnuCash uses (section and name) stay in here, so a request can
reach nothing that is not listed. Values are checked before they leave Python.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from .sanitize import encode


class ReportError(Exception):
    """Carries the API's error shape. `details` is for the server log, not for users."""

    details = ""

    def __init__(self, code, message, field=None):
        super().__init__(message)
        self.code, self.message, self.field = code, message, field


@dataclass(frozen=True)
class Option:
    id: str
    label: str
    type: str  # date, choice, bool, text, account, accounts, currency, customer, vendor, invoice, budget
    section: str
    name: str
    default: object = None
    kind: str = ""  # how run.scm converts the value, when it differs from the type
    choices: tuple = ()  # (value, label) pairs
    required: bool = False
    help: str = ""


@dataclass(frozen=True)
class Report:
    title: str
    description: str
    group: str
    template: str  # GnuCash's own id for the report
    options: tuple
    fixed: tuple = ()  # (section, name, kind, value), always applied first


STYLESHEET = "CSS-based stylesheet (experimental)"  # the only one with cell classes
MAX_COLUMNS = 60
MAX_ACCOUNTS = 5000
MAX_TEXT = 500
_GUID = re.compile(r"[0-9a-f]{32}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_CURRENCY = re.compile(r"[A-Z]{3}")
_MONTHS = {"MonthDelta": 1, "QuarterDelta": 3, "HalfYearDelta": 6, "YearDelta": 12}

DEPTHS = (("all", "All levels"),) + tuple((str(n), str(n)) for n in range(1, 7))
COMPARE = (
    ("disabled", "No comparison"),
    ("MonthDelta", "Monthly columns"),
    ("QuarterDelta", "Quarterly columns"),
    ("HalfYearDelta", "Half-yearly columns"),
    ("YearDelta", "Yearly columns"),
)
PRICES = (
    ("pricedb-nearest", "Price closest to the report date"),
    ("pricedb-latest", "Most recent price"),
)
STATUSES = (
    ("all", "All"),
    ("unreconciled", "Not reconciled"),
    ("cleared", "Cleared"),
    ("reconciled", "Reconciled"),
)


def _start(name="Start Date", section="General", kind="", label="From"):
    return Option("start", label, "date", section, name, "year_start", kind)


def _end(name="End Date", section="General", kind="", label="To", id="end"):
    return Option(id, label, "date", section, name, "today", kind)


def _date(name):
    return _end(name, label="As of", id="date")


def _accounts(name="Accounts", default=None, help="Leave empty for all accounts."):
    return Option("accounts", "Accounts", "accounts", "Accounts", name, default, help=help)


def _depth(name="Levels of Subaccounts", default="all"):
    return Option("depth", "Account levels to show", "choice", "Accounts", name, default, choices=DEPTHS)


def _currency(section="Commodities"):
    return Option("currency", "Currency", "currency", section, "Report's currency",
                  help="Leave empty for the book's main currency.")


def _flag(id, label, section, name, default):
    return Option(id, label, "bool", section, name, default)


_COLUMNS = (
    _depth(),
    _accounts(),
    _flag("show_zero", "Show accounts with a zero balance", "Display",
          "Include accounts with zero total balances", False),
    _currency(),
    _flag("show_rates", "Show exchange rates and share prices", "Commodities", "Show Exchange Rates", False),
)
_COLUMNS_FIXED = (
    ("Commodities", "Common Currency", "bool", True),
    ("General", "Enable dual columns", "bool", False),
    ("General", "Enable chart", "bool", False),
)


def _omit_zeros(balance_sheet):
    """On only if an account cannot be converted, which run.scm finds out (note-unpriced!)."""
    return ("Display", "Omit zero balance figures", "if_unpriced", balance_sheet)


_COMPARE = Option("compare", "Compare periods", "choice", "General", "Period duration", "disabled",
                  choices=COMPARE)

_SEARCH = Option("search", "Only transactions containing", "text", "Filter", "Transaction Filter", "",
                 help="Looks in the description, notes and memo.")
_TRANSACTION_FIXED = (("Filter", "Transaction Filter is case insensitive", "bool", True),)


def _aging(who):
    return (
        _end("To", label="As of", id="date"),
        Option("based_on", "Count days from", "choice", "General", "Due or Post Date", "duedate",
               choices=(("duedate", "Due date"), ("postdate", "Posted date"))),
        Option("sort_by", "Sort by", "choice", "General", "Sort By", "name",
               choices=(("name", "Name"), ("total", "Total owed"), ("oldest-bracket", "Oldest amount"))),
        _flag("show_zero", f"Show {who} with nothing owing", "General", "Show zero balance items", False),
    )


# GnuCash leaves out inactive customers and vendors, even when money is still owed.
_AGING_FIXED = (("General", "Show all owners including inactive", "bool", True),)


def _owner(kind):
    label = kind.capitalize()
    return (
        Option(kind, label, kind, "General", label, kind="owner", required=True),
        _start("From"),
        _end("To"),
        Option("based_on", "Count days from", "choice", "General", "Due or Post Date", "duedate",
               choices=(("duedate", "Due date"), ("postdate", "Posted date"))),
    )


REPORTS = {
    "balance_sheet": Report(
        "Balance sheet", "What the business owns and owes on a date.", "Financial statements",
        "065d5d5a77ba11e8b31e83ada73c5eea",
        (
            _end(label="As of", id="date"),
            _COMPARE,
            Option("start", "Compare from", "date", "General", "Start Date", "last_year_end",
                   help="Used only when comparing periods. The first date to show, such as 31 December."),
            *_COLUMNS,
        ),
        _COLUMNS_FIXED + (("General", "Report name", "string", "Balance sheet"), _omit_zeros(True)),
    ),
    "income_statement": Report(
        "Profit and loss", "Income, expenses and net income for a period.", "Financial statements",
        "0e94fd0277ba11e8825d43e27232c9d4",
        (_start(), _end(), _COMPARE, *_COLUMNS),
        _COLUMNS_FIXED + (
            ("General", "Report name", "string", "Profit and loss"),
            ("General", "If more than 1 period column, include overall period?", "bool", True),
            _omit_zeros(False),
        ),
    ),
    "cash_flow": Report(
        "Cash flow", "Money in and out of the chosen accounts.", "Financial statements",
        "f8748b813fab4220ba26e743aedf38da",
        (
            _start(), _end(),
            _accounts("Account", "report", "Leave empty for all bank, cash and asset accounts."),
            _depth("Account Display Depth"),
            _currency("General"),
        ),
    ),
    "equity_statement": Report(
        "Equity statement", "How the owners' equity changed over a period.", "Financial statements",
        "c2a996c8970f43448654ca84f17dda24",
        (_start(), _end(), _currency()),
        # Closing the year would otherwise add the same amount to both figures.
        (("Entries", "Leave closing entries out of investments and withdrawals", "bool", True),),
    ),
    "trial_balance": Report(
        "Trial balance", "Debit and credit balance of every account.", "Accountant",
        "216cd0cf6931453ebcce85415aba7082",
        (
            _date("Date of Report"),
            _start("Start of Adjusting/Closing", label="Start of period"),
            _depth(), _accounts(), _currency(),
        ),
        (("General", "Report variation", "choice", "current"),),
    ),
    "general_ledger": Report(
        "General ledger", "Every transaction, grouped by account, with running balances.", "Accountant",
        "2e22929e5c5b4b769f615a815ef0c20f",
        (_start(), _end(), _accounts(), _SEARCH),
        # GnuCash groups by account code, which runs accounts without a code together.
        _TRANSACTION_FIXED + (("Sorting", "Primary Key", "choice", "account-name"),),
    ),
    "general_journal": Report(
        "General journal", "Every transaction in date order, with all its lines.", "Accountant",
        "25455562bd234dd0b048ecc5a8af9e43",
        (
            _start("query", "__reg", "query_start"),
            _end("query", "__reg", "query_end"),
            _flag("show_notes", "Show notes", "__reg", "double", False),
        ),
    ),
    "transaction_report": Report(
        "Transactions", "A list of transactions you can filter, sort and total.", "Accountant",
        "2fe3b9833af044abb929a88d5a59620f",
        (
            _start(), _end(), _accounts(), _SEARCH,
            Option("sort_by", "Group by", "choice", "Sorting", "Primary Key", "account-name",
                   choices=(("account-name", "Account"), ("date", "Date"),
                            ("corresponding-acc-name", "Other account"), ("description", "Description"),
                            ("number", "Number"), ("amount", "Amount"))),
            Option("subtotal", "Date subtotals", "choice", "Sorting", "Primary Subtotal for Date Key",
                   "monthly", help="Used when grouping by date.",
                   choices=(("none", "None"), ("weekly", "Weekly"), ("monthly", "Monthly"),
                            ("quarterly", "Quarterly"), ("yearly", "Yearly"))),
            Option("detail", "Detail", "choice", "Display", "Detail Level", "single",
                   choices=(("single", "One line per transaction"), ("multi-line", "One line per split"))),
            Option("status", "Status", "choice", "Filter", "Reconciled Status", "all", choices=STATUSES),
            _flag("show_notes", "Show notes", "Display", "Notes", False),
        ),
        _TRANSACTION_FIXED,
    ),
    "account_summary": Report(
        "Account summary", "Balance of each account on a date.", "Accountant",
        "3298541c236b494998b236dfad6ad752",
        (
            _date("Date"), _depth(), _accounts(),
            _flag("show_zero", "Show accounts with a zero balance", "Display",
                  "Include accounts with zero total balances", False),
            _currency(),
        ),
    ),
    "reconcile_report": Report(
        "Reconciliation", "Reconciled and open items for one account.", "Accountant",
        "e45218c6d76f11e7b5ef0800277ef320",
        (
            Option("account", "Account", "account", "Accounts", "Accounts", kind="accounts", required=True),
            _start(label="Reconciled from"), _end(label="Reconciled to"),
        ),
    ),
    "receivable_aging": Report(
        "Receivable aging", "What customers owe, by how late it is.", "Customers and vendors",
        "9cf76bed17f14401b8e3e22d0079cb98", _aging("customers"), _AGING_FIXED,
    ),
    "payable_aging": Report(
        "Payable aging", "What you owe vendors, by how late it is.", "Customers and vendors",
        "e57770f2dbca46619d6dac4ac5469b50", _aging("vendors"), _AGING_FIXED,
    ),
    "customer_report": Report(
        "Customer statement", "Invoices, payments and balance for one customer.", "Customers and vendors",
        "c146317be32e4948a561ec7fc89d15c1", _owner("customer"),
    ),
    "vendor_report": Report(
        "Vendor statement", "Bills, payments and balance for one vendor.", "Customers and vendors",
        "d7d1e53505ee4b1b82efad9eacedaea0", _owner("vendor"),
    ),
    "invoice": Report(
        "Printable invoice", "One invoice or bill, ready to print.", "Customers and vendors",
        "5123a759ceb9483abf2182d01c140e8d",
        (
            Option("invoice", "Invoice or bill", "invoice", "General", "Invoice Number", required=True),
            Option("title", "Title", "text", "General", "Custom Title", "",
                   help="Leave empty to use the usual title."),
            Option("notes", "Message at the bottom", "text", "Display", "Extra Notes",
                   "Thank you for your patronage!"),
            _flag("show_payments", "Show payments", "Display", "Payments", True),
        ),
    ),
    "budget_report": Report(
        "Budget", "Budgeted and actual amounts for each period.", "Planning and investments",
        "810ed4b25ef0486ea43bbd3dddb32b11",
        (
            Option("budget", "Budget", "budget", "General", "Budget", required=True),
            _depth("Account Display Depth"),
            _accounts("Account", "report"),
            _flag("show_actual", "Show actual amounts", "Display", "Show Actual", True),
            _flag("show_difference", "Show the difference", "Display", "Show Difference", True),
            _flag("show_total", "Show a total column", "Display", "Show Column with Totals", True),
            _flag("show_zero", "Show accounts with no amounts", "Display",
                  "Include accounts with zero total balances and budget values", False),
            _flag("cumulative", "Add up amounts across periods", "General", "Use accumulated amounts", False),
        ),
    ),
    "investment_portfolio": Report(
        "Investment portfolio", "Value, cost and gain for each holding.", "Planning and investments",
        "21d7cfc59fc74f22887596ebde7e462d",
        (
            _date("Date"),
            _accounts(default="report", help="Leave empty for all stock and fund accounts."),
            # Oldest first, like the gains the app itself works out when shares are sold.
            Option("basis", "Cost method", "choice", "General", "Basis calculation method", "fifo-basis",
                   choices=(("average-basis", "Average cost"), ("fifo-basis", "First in, first out"),
                            ("filo-basis", "Last in, first out"))),
            Option("prices", "Prices", "choice", "General", "Price Source", "pricedb-nearest", choices=PRICES),
            _flag("show_zero", "Show accounts with no shares", "Accounts",
                  "Include accounts with no shares", False),
            _currency("General"),
        ),
    ),
}


def _default(option, today, fiscal_year_start):
    """The option's default as a form would show it."""
    if option.type == "date":
        year_start = date.fromisoformat(f"{today.year}-{fiscal_year_start}")
        if year_start > today:
            year_start = year_start.replace(year=today.year - 1)
        return {
            "today": today,
            "year_start": year_start,
            "last_year_end": year_start - timedelta(1),
        }[option.default].isoformat()
    if option.type == "accounts":
        return []
    return option.default


def catalogue(today=None, fiscal_year_start="01-01"):
    """Describe every report and its options, for building forms. JSON-ready.

    `fiscal_year_start` is `MM-DD`, as `book.settings` gives it. Dates that start a period
    default to the start of that year.
    """
    today = today or date.today()
    return [
        {
            "id": report_id,
            "title": report.title,
            "description": report.description,
            "group": report.group,
            "options": [
                {
                    "id": option.id,
                    "label": option.label,
                    "type": option.type,
                    "required": option.required,
                    "default": _default(option, today, fiscal_year_start),
                    "choices": [{"value": value, "label": label} for value, label in option.choices],
                    "help": option.help,
                }
                for option in report.options
            ],
        }
        for report_id, report in REPORTS.items()
    ]


def _is_guid(value):
    return isinstance(value, str) and _GUID.fullmatch(value)


def _check(option, value):
    """Return the value in the form run.scm expects, or raise ReportError."""

    def bad(message):
        return ReportError("invalid", message, option.id)

    kind = option.kind or option.type
    if option.type == "date":
        try:
            if not isinstance(value, str) or not _DATE.fullmatch(value):
                raise ValueError
            if not 1900 <= date.fromisoformat(value).year <= 2199:
                raise ValueError
        except ValueError:
            raise bad(f"{option.label} must be a date like 2025-12-31.") from None
    elif option.type == "choice":
        if not isinstance(value, str) or value not in dict(option.choices):
            raise bad(f"{option.label} is not one of the choices.")
    elif option.type == "bool":
        if not isinstance(value, bool):
            raise bad(f"{option.label} must be true or false.")
    elif option.type == "text":
        kind = "string"
        if not isinstance(value, str) or len(value) > MAX_TEXT or not value.replace("\n", " ").isprintable():
            raise bad(f"{option.label} must be plain text of at most {MAX_TEXT} characters.")
        value = encode(value)
    elif option.type == "currency":
        if not isinstance(value, str) or not _CURRENCY.fullmatch(value):
            raise bad("Currency must be a three-letter code like USD.")
    elif option.type == "accounts":
        if not isinstance(value, list) or len(value) > MAX_ACCOUNTS or not all(map(_is_guid, value)):
            raise bad("Accounts must be a list of account ids.")
    elif not _is_guid(value):
        raise bad(f"{option.label} is not a valid id.")
    elif option.type == "account":
        value = [value]
    return kind, value


def _check_dates(report, values):
    first = values.get("start")
    last = values.get("end") or values.get("date")
    compare = values.get("compare", "disabled")
    if not first or not last or ("compare" in values and "date" in values and compare == "disabled"):
        return
    if first > last:
        raise ReportError("invalid", "The first date must not be after the last date.", "start")
    if compare != "disabled":
        a, b = date.fromisoformat(first), date.fromisoformat(last)
        if ((b.year - a.year) * 12 + b.month - a.month) / _MONTHS[compare] > MAX_COLUMNS:
            raise ReportError("invalid", "That is too many columns. Choose longer periods.", "compare")


def build_request(report_id, options, today=None, fiscal_year_start="01-01"):
    """Check a request and turn it into the template and typed settings for run.scm."""
    report = REPORTS.get(report_id) if isinstance(report_id, str) else None
    if report is None:
        raise ReportError("not_found", "There is no such report.", "report")
    if not isinstance(options, dict):
        raise ReportError("invalid", "Options must be an object.", "options")
    known = {option.id for option in report.options}
    for name in options:
        if name not in known:
            raise ReportError("invalid", "This report has no such option.", str(name)[:60])

    today = today or date.today()
    # A start date left out means the start of the fiscal year the report ends in.
    end = next((option for option in report.options if option.id in ("end", "date")), None)
    if end and options.get(end.id):
        _check(end, options[end.id])
        today = date.fromisoformat(options[end.id])
    values = {}
    settings = [("General", "Stylesheet", "choice", STYLESHEET, None)]
    settings += [(*fixed, None) for fixed in report.fixed]
    for option in report.options:
        value = options.get(option.id)
        if value in (None, []) or (value == "" and option.type != "text"):
            if option.required:
                raise ReportError("invalid", f"Choose a value for {option.label.lower()}.", option.id)
            if option.type == "accounts":
                if option.default != "report":  # "report" keeps GnuCash's own choice of accounts
                    settings.append((option.section, option.name, "all_accounts", None, option.id))
                continue
            if option.type == "currency":
                settings.append((option.section, option.name, "book_currency", None, option.id))
                continue
            value = _default(option, today, fiscal_year_start)
        kind, checked = _check(option, value)
        values[option.id] = value
        settings.append((option.section, option.name, kind, checked, option.id))
    _check_dates(report, values)
    return {"title": report.title, "template": report.template, "options": settings}
