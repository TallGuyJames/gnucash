"""Every offered report, run on a synthetic book.

Needs GNCWEB_GNUCASH: an install prefix or build directory that has the headless reports and
the Python bindings (the bindings only make the test book). Expected figures come from the
engine's own account balances, worked out in make_book.py, not from the reports.
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import date
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import pytest

from web import reports
from web.reports import ReportError, catalogue, run_report
from web.reports.catalogue import REPORTS, build_request
from web.reports.sanitize import clean, encode

PERIOD = {"start": "2025-01-01", "end": "2025-06-30"}
DAY = {"date": "2025-06-30"}


def make(script, folder):
    path, facts = folder / "book.gnucash", folder / "facts.json"
    env = reports._environment(folder)
    env["PYTHONPATH"] = str(next(Path(os.environ["GNCWEB_GNUCASH"]).glob("lib/python3*/site-packages")))
    subprocess.run(
        [sys.executable, Path(__file__).with_name(script), path, facts],
        env=env, check=True, capture_output=True, timeout=60,
    )
    path.chmod(0o444)
    return path, json.loads(facts.read_text())


@pytest.fixture(scope="session")
def book(tmp_path_factory):
    return make("make_book.py", tmp_path_factory.mktemp("book"))


@pytest.fixture(scope="session")
def awkward(tmp_path_factory):
    return make("make_awkward_book.py", tmp_path_factory.mktemp("awkward"))


@pytest.fixture(scope="session")
def facts(book):
    return book[1]


@pytest.fixture(scope="session")
def requests(facts):
    accounts = facts["accounts"]
    return {
        "balance_sheet": DAY,
        "income_statement": PERIOD,
        "cash_flow": PERIOD,
        "equity_statement": PERIOD,
        "trial_balance": DAY,
        "general_ledger": PERIOD,
        "general_journal": PERIOD,
        "transaction_report": PERIOD,
        "account_summary": DAY,
        "reconcile_report": PERIOD | {"account": accounts["checking"]},
        "receivable_aging": DAY,
        "payable_aging": DAY,
        "customer_report": PERIOD | {"customer": facts["customer"]},
        "vendor_report": PERIOD | {"vendor": facts["vendor"]},
        "invoice": {"invoice": facts["invoice"]},
        "budget_report": {"budget": facts["budget"]},
        "investment_portfolio": DAY,
    }


@pytest.fixture
def run(book, requests):
    def go(report, **options):
        return asyncio.run(run_report(book[0], report, requests[report] | options))

    return go


def cells(html):
    """The page's text, one item per table cell."""
    body = html[html.index("<body>"):]
    parts = re.split(r"</?(?:td|th|tr|table|h3|div|br)\b[^>]*>", body)
    texts = (unescape(re.sub(r"<[^>]*>", "", part)).strip() for part in parts)
    return [text for text in texts if text]


def cents(text):
    match = re.fullmatch(r"(-?)\$([\d,]+)\.(\d\d)", text)
    return match and (-1 if match[1] else 1) * int(match[2].replace(",", "") + match[3])


def amounts(html, label):
    """The run of money cells that follows the last cell reading `label`."""
    texts = cells(html)
    at = len(texts) - 1 - texts[::-1].index(label)
    found = []
    for text in texts[at + 1:]:
        if cents(text) is None:
            break
        found.append(cents(text))
    return found


def change(facts, *keys, start="2024-12-31", end="2025-06-30"):
    return sum(facts["balances"][end][key] - facts["balances"][start][key] for key in keys)


def net_income(facts, **dates):
    return -change(facts, "sales", "interest", "rent", "supplies", **dates)


def assets(facts, day="2025-06-30"):
    held = facts["balances"][day]
    # Shares are in hundredths; the only price is 60.00.
    return held["checking"] + held["savings"] + held["receivable"] + held["stock"] * 60


# Paper

CHROMIUM = os.environ.get("GNCWEB_CHROMIUM") or next(
    map(str, Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell")), None)
MONTHS = {"date": "2025-12-31", "compare": "MonthDelta"}


@pytest.mark.skipif(not (CHROMIUM and shutil.which("pdftotext")), reason="needs Chromium and pdftotext")
@pytest.mark.parametrize("report, options, wide", [
    ("balance_sheet", {}, False),
    ("balance_sheet", MONTHS | {"start": "2025-09-30"}, False),
    ("balance_sheet", MONTHS | {"start": "2025-01-31"}, True),
    ("budget_report", {}, True),
    ("investment_portfolio", {}, True),
    ("customer_report", {}, False),
    ("invoice", {}, False),
])
def test_nothing_is_cut_off_on_letter_paper(report, options, wide, run, tmp_path):
    html = run(report, **options)
    (tmp_path / "page.html").write_text(html, "utf-8")
    subprocess.run([CHROMIUM, "--no-sandbox", "--no-pdf-header-footer", f"--print-to-pdf={tmp_path}/page.pdf",
                    f"file://{tmp_path}/page.html"], check=True, capture_output=True, timeout=60)
    words = subprocess.run(["pdftotext", "-bbox", tmp_path / "page.pdf", "-"],
                           check=True, capture_output=True, text=True).stdout
    width, height = map(float, re.search(r'<page width="([\d.]+)" height="([\d.]+)"', words).groups())
    assert (width, height) == ((792, 612) if wide else (612, 792))
    assert max(map(float, re.findall(r'xMax="([\d.]+)"', words))) < width - 20
    money = r"\$[\d,]+\.\d\d"
    assert re.findall(money, words) and len(re.findall(money, words)) == len(re.findall(money, html))


def test_very_wide_and_very_long_text_still_fits():
    page = clean("<table><tr>" + "<td>$1,234,567.89</td>" * 60 + "</tr></table>", "T")
    width = int(re.search(r"@page { size: (\d+)pt", page)[1])
    assert width > 60 * 13 * 5 * 0.45 and "font-size: 5.0pt" in page
    page = clean(f"<table><tr><td>{'x' * 100}</td><td>2025-06-30</td></tr></table>", "T")
    assert "size: portrait" in page and page.count("<wbr>") == 3 and '<span class="day">2025-06-30</span>' in page


# Safety


@pytest.mark.parametrize("report", REPORTS)
def test_page_is_safe_and_book_is_untouched(report, run, book):
    before = hashlib.sha256(book[0].read_bytes()).hexdigest()
    files = sorted(os.listdir(book[0].parent))
    html = run(report)
    assert hashlib.sha256(book[0].read_bytes()).hexdigest() == before
    assert sorted(os.listdir(book[0].parent)) == files

    seen = []

    class Look(HTMLParser):
        def handle_starttag(self, tag, attrs):
            seen.append(tag)
            assert tag not in {"script", "img", "a", "link", "iframe", "object", "base", "form"}
            for name, _ in attrs:
                assert not name.startswith("on") and name not in {"href", "src", "srcset", "action"}

    Look().feed(html)
    assert "table" in seen
    assert not re.search(r"https?://|file:|gnc-\w+:|url\(|@import", html)
    assert not re.search("[\ue0f0-\ue0f4]", html)
    assert "@page" in html and "default-src 'none'" in html


@pytest.mark.parametrize("report, which", [
    ("general_ledger", 0), ("general_ledger", 1), ("general_journal", 1), ("transaction_report", 1),
    ("balance_sheet", 0), ("trial_balance", 0), ("account_summary", 0), ("cash_flow", 0),
    ("receivable_aging", 2), ("customer_report", 2), ("invoice", 2), ("invoice", 3),
])
def test_hostile_text_is_shown_as_text(report, which, run, facts):
    html = run(report)
    assert facts["hostile"][which] in " ".join(cells(html))
    assert "<script" not in html.lower()


def test_cleaner_drops_what_a_report_should_never_contain():
    page = clean(
        '<style>p{color:red}q{background:url(http://x/)}</style>'
        '<body onload="x()"><p style="background:url(//x)" onclick="x()">a &amp; b &lt;i&gt;</p>'
        '<a href="javascript:x()">link</a><img src="http://x/"/><script>bad()</script>'
        '<svg><script>bad()</script></svg><iframe src="//x">bad</iframe>' + encode("<b>'\"&"),
        "T<i>",
    )
    body = page[page.index("<body>"):]
    assert body == "<body><p>a &amp; b &lt;i&gt;</p>link&lt;b&gt;&#x27;&quot;&amp;</body></html>\n"
    assert "url(" not in page and "color:red" in page and "T&lt;i&gt;" in page


def test_encoding_is_undone_exactly():
    text = "<a> & \"b\" 'c' &amp; ＜全角＞ ＆ ＂ ＇ ： a:b"
    page = clean(f"<p>{encode(text)}</p>", "T")
    assert unescape(re.search("<p>(.*)</p>", page)[1]) == text


def test_option_text_is_never_code(run):
    text = '") (system "touch /tmp/gncweb-pwned") <script>x</script> #{a}# \\'
    html = run("invoice", title=text, notes=text)
    assert " ".join(cells(html)).count(text) == 2
    assert not Path("/tmp/gncweb-pwned").exists()


def test_no_gui_library_in_the_process(tmp_path):
    env = reports._environment(tmp_path)
    modules = "(gnucash report) (gnucash reports) (gnucash report stylesheets css)"
    script = f'(use-modules (ice-9 textual-ports) {modules})' \
             '(display (call-with-input-file "/proc/self/maps" get-string-all))'
    maps = subprocess.run(["guile", "--no-auto-compile", "-c", script], env=env, check=True,
                          capture_output=True, text=True, timeout=60).stdout
    assert "libgnc-report" in maps
    assert not re.search(r"libgtk|libgdk|webkit", maps, re.I)


# Figures


def test_balance_sheet(run, facts):
    html = run("balance_sheet")
    held = facts["balances"]["2025-06-30"]
    liabilities = -held["card"] - held["payable"]
    assert amounts(html, "Total For Asset") == [assets(facts)]
    assert amounts(html, "Total For Liability") == [liabilities]
    assert amounts(html, "Total For Equity") == [assets(facts) - liabilities]
    assert amounts(html, "Total For Liability and Equity") == [assets(facts)]
    assert amounts(html, "Retained Earnings") == [net_income(facts)]


def test_balance_sheet_compared_by_quarter(run, facts):
    html = run("balance_sheet", compare="QuarterDelta", start="2024-12-31")
    expected = [assets(facts, day) for day in ("2025-06-30", "2025-03-31", "2024-12-31")]
    assert amounts(html, "Total For Asset") == expected
    assert amounts(html, "Total For Liability and Equity") == expected


def test_income_statement(run, facts):
    html = run("income_statement")
    assert amounts(html, "Total For Income") == [-change(facts, "sales", "interest")]
    assert amounts(html, "Total For Expense") == [change(facts, "rent", "supplies")]
    assert amounts(html, "Total For Net Income") == [net_income(facts)]


def test_income_statement_compared_by_quarter(run, facts):
    html = run("income_statement", compare="QuarterDelta")
    assert amounts(html, "Total For Net Income") == [
        net_income(facts),
        net_income(facts, start="2025-03-31"),
        net_income(facts, end="2025-03-31"),
    ]


def test_accounts_and_depth_options(run, facts):
    html = run("income_statement", accounts=[facts["accounts"]["rent"]])
    assert amounts(html, "Total For Expense") == [change(facts, "rent")]
    assert "Sales" not in cells(html)
    assert "Checking" in cells(run("balance_sheet"))
    shallow = run("balance_sheet", depth="1")
    assert "Checking" not in cells(shallow)
    assert amounts(shallow, "Total For Asset") == [assets(facts)]


def test_cash_flow(run, facts):
    # Bank accounts plus the shares, which were bought for 500.00.
    assert amounts(run("cash_flow"), "Difference") == [change(facts, "checking", "savings") + 50000]


def test_full_account_names_use_a_colon(run):
    assert "Assets:Accounts receivable" in cells(run("cash_flow"))
    assert "Assets:Checking" in cells(run("general_journal"))


def test_equity_statement(run, facts):
    html = run("equity_statement")
    held = facts["balances"]["2025-06-30"]
    assert amounts(html, "Net income for Period") == [net_income(facts)]
    assert amounts(html, "Withdrawals for Period") == [held["draws"]]
    assert amounts(html, "Capital, 2025-06-30") == [assets(facts) + held["card"] + held["payable"]]


def test_trial_balance(run, facts):
    texts = cells(run("trial_balance"))
    held = facts["balances"]["2025-06-30"]
    debits = sum(value for key, value in held.items() if value > 0 and key != "stock") + 50000
    credits = -sum(value for value in held.values() if value < 0)
    assert debits == credits
    assert [cents(text) for text in texts[-2:]] == [debits, credits]


def test_trial_balance_amounts_are_under_their_headings(run):
    rows = [[unescape(re.sub("<[^>]*>", "", cell)).strip() for cell in re.findall("<t[dh].*?</t[dh]>", row, re.S)]
            for row in re.findall("<tr.*?</tr>", run("trial_balance"), re.S)]
    head = next(row for row in rows if "Debit" in row)
    found = {row[0]: row for row in rows}
    assert cents(found["Checking"][head.index("Debit")]) and not found["Checking"][head.index("Credit")]
    assert cents(found["Sales"][head.index("Credit")]) and not found["Sales"][head.index("Debit")]


def test_general_ledger(run, facts):
    texts = cells(run("general_ledger"))
    held = facts["balances"]["2025-06-30"]
    for key, name, sign in (("checking", "Checking", 1), ("rent", "Rent", 1), ("sales", "Sales", -1),
                            ("receivable", "Accounts receivable", 1)):
        # The cell before each total is the last running balance.
        assert cents(texts[texts.index(f"Total For {name}") - 1]) == sign * held[key]


def test_general_ledger_search(run):
    texts = cells(run("general_ledger", search="refund <SCRIPT>"))
    assert "$45.67" in texts and "Office rent" not in texts


def test_general_journal(run):
    texts = cells(run("general_journal"))
    dates = [text for text in texts if re.fullmatch(r"\d{4}-\d\d-\d\d", text)]
    # 6 rents, 6 sales, 4 others, 2 invoices, 1 bill, 1 payment. The 2024 entries are outside.
    assert len(dates) == 20 and dates == sorted(dates)
    assert dates[0] >= "2025-01-01" and dates[-1] <= "2025-06-30"
    later = cells(run("general_journal", start="2025-06-03", end="2025-06-15"))
    assert sum(bool(re.fullmatch(r"\d{4}-\d\d-\d\d", text)) for text in later) == 2


def test_transaction_report(run, facts):
    html = run("transaction_report")
    for key, name in (("checking", "Checking"), ("rent", "Rent"), ("receivable", "Accounts receivable")):
        assert amounts(html, f"Total For {name}") == [change(facts, key)]
    unreconciled = cells(run("transaction_report", accounts=[facts["accounts"]["rent"]],
                             sort_by="date", subtotal="quarterly", detail="multi-line", status="unreconciled"))
    assert "Office rent" in unreconciled and "Counter sales" not in unreconciled


def test_account_summary(run, facts):
    html = run("account_summary")
    held = facts["balances"]["2025-06-30"]
    # What is owed, earned or put in by the owner is a credit, and shows as a positive amount.
    for key, name, sign in (("checking", "Checking", 1), ("sales", "Sales", -1), ("card", "Credit card", -1),
                            ("draws", "Owner draws", -1), ("supplies", "Supplies", 1)):
        assert amounts(html, name)[:1] == [sign * held[key]]


def test_notes_are_printed_only_when_asked_for(run, requests):
    for report in requests:
        assert "Private note" not in run(report), report
    for report in ("general_journal", "transaction_report"):
        assert "Private note on Office rent" in " ".join(cells(run(report, show_notes=True)))


def test_reconcile_report(run, facts):
    into, out = amounts(run("reconcile_report"), "Total For Reconciled")
    assert (into, out) == (1000000, 3 * 120000)
    into, out = amounts(run("reconcile_report"), "Grand Total")
    assert into - out == facts["balances"]["2025-06-30"]["checking"]


def test_aging(run, facts):
    held = facts["balances"]["2025-06-30"]
    for report, owed in (("receivable_aging", held["receivable"]), ("payable_aging", -held["payable"])):
        *buckets, total = amounts(run(report), "Total")
        assert len(buckets) == 6 and sum(buckets) == total == owed
    # Due 12 March, so 110 days late. The second invoice is not due yet.
    assert amounts(run("receivable_aging"), "Total") == [0, 20000, 0, 0, 0, 49999, 69999]


def test_owner_reports(run, facts):
    held = facts["balances"]["2025-06-30"]
    assert amounts(run("customer_report"), "Total Due") == [held["receivable"]]
    assert amounts(run("vendor_report"), "Total Due") == [-held["payable"]]


def test_invoice(run, facts):
    html = run("invoice")
    assert amounts(html, "Total Price") == [3 * 25000 + 4999]
    assert amounts(html, "Amount Due") == [3 * 25000 + 4999 - 30000]
    bill = run("invoice", invoice=facts["bill"], notes="")
    assert amounts(bill, "Amount Due") == [8250]
    assert "Thank you for your patronage!" not in cells(bill)


def test_budget(run, facts):
    rent = amounts(run("budget_report"), "Rent")
    assert rent[-3:] == [6 * 125000, change(facts, "rent"), 6 * 125000 - change(facts, "rent")]
    assert len(rent) == 7 * 3
    # Planned and earned income are positive too.
    sales = amounts(run("budget_report"), "Sales")
    assert sales[-3:] == [6 * 220000, -change(facts, "sales"), 6 * 220000 + change(facts, "sales")]


def test_investment_portfolio(run):
    html = run("investment_portfolio")
    # Basis, value, money in, money out, realized, unrealized, total gain.
    assert amounts(html, "Total")[:7] == [50000, 60000, 50000, 0, 0, 10000, 10000]


# Awkward data: tax, credit note, part payments, two currencies, a void, a closed June year


YEAR = {"start": "2024-07-01", "end": "2025-06-30"}


@pytest.fixture
def run_awkward(awkward):
    return lambda report, options: asyncio.run(run_report(awkward[0], report, options))


def dollars(held, *keys, rate=120):
    """Cents, with the euro accounts at the year-end price of 1.20 unless told otherwise."""
    return sum(held[key] * rate // 100 if key in ("euro", "travel") else held[key] for key in keys)


def test_awkward_balance_sheet(run_awkward, awkward):
    html = run_awkward("balance_sheet", DAY)
    held = awkward[1]["balances"]["2025-06-30"]
    owned = dollars(held, "checking", "euro", "receivable")
    owed = -dollars(held, "payable", "tax")
    assert amounts(html, "Total For Asset") == [owned]
    assert amounts(html, "Total For Liability") == [owed]
    assert amounts(html, "Total For Equity") == [owned - owed]
    assert amounts(html, "Total For Liability and Equity") == [owned]


def test_awkward_profit_ignores_closing_and_void(run_awkward, awkward):
    html = run_awkward("income_statement", YEAR)
    held = awkward[1]["before_closing"]["2025-06-30"]
    income, spent = -held["sales"], dollars(held, "rent", "supplies", "travel")
    assert income and spent
    assert amounts(html, "Total For Income") == [income]
    assert amounts(html, "Total For Expense") == [spent]
    assert amounts(html, "Total For Net Income") == [income - spent]


def note(html):
    found = re.search('<p class="note">(.*?)</p>', html)
    return found and unescape(found[1])


@pytest.fixture
def run_unpriced(awkward, tmp_path):
    """A dollar book with euro accounts and no exchange rate."""
    book = tmp_path / "book.gnucash"
    book.write_bytes(awkward[0].read_bytes())
    with closing(sqlite3.connect(book)) as db:
        db.execute("DELETE FROM prices")
        db.commit()
    return lambda report, options: asyncio.run(run_report(book, report, options))


def test_an_empty_account_without_an_exchange_rate_adds_no_line(run_unpriced):
    # The euro expense account had nothing in it in these months, nor any account before the start.
    html = run_unpriced("income_statement", PERIOD | {"compare": "QuarterDelta"})
    assert "€" not in html[html.index("<body>"):] and amounts(html, "Total For Income")
    assert note(html) is None
    html = run_unpriced("balance_sheet", {"date": "2024-06-29"})
    assert "€" not in html[html.index("<body>"):] and note(html) is None


def test_amounts_without_an_exchange_rate_are_shown_and_explained(run_unpriced, run_awkward):
    for report, options, amount in (
        ("balance_sheet", DAY, "€900.00"),
        ("balance_sheet", DAY | {"start": "2025-03-31", "compare": "MonthDelta"}, "€900.00"),
        ("income_statement", YEAR, "€100.00"),
    ):
        html = run_unpriced(report, options)
        assert amount in html and "€0.00" not in html
        assert note(html) == (
            "Amounts in EUR could not be converted to USD, because an exchange rate or price is missing. "
            "They are listed separately and are not in the USD totals."
        )
        # With a rate everything is converted, and there is nothing to explain.
        assert note(run_awkward(report, options)) is None


def test_an_empty_book_shows_zero_totals(book, tmp_path):
    empty = tmp_path / "book.gnucash"
    empty.write_bytes(book[0].read_bytes())
    with closing(sqlite3.connect(empty)) as db:
        for table in ("transactions", "splits", "prices", "entries", "invoices", "lots"):
            db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM accounts WHERE name = 'Example Corp'")
        db.commit()
    check_empty_statements(empty)


def check_empty_statements(path):
    for report, options, labels in (
        ("balance_sheet", DAY, ("Asset", "Liability", "Equity", "Liability and Equity")),
        ("balance_sheet", DAY | {"start": "2025-03-31", "compare": "MonthDelta"}, ("Asset", "Liability and Equity")),
        ("income_statement", PERIOD, ("Income", "Expense", "Net Income")),
    ):
        html = asyncio.run(run_report(path, report, options))
        for label in labels:
            assert set(amounts(html, f"Total For {label}")) == {0}, (report, label)
        assert note(html) is None


CHARTS = ("medical_contractor", "security_consulting", "travel_agency", "business")


@pytest.mark.skipif(
    not (Path(os.environ["GNCWEB_GNUCASH"]) / "lib/libgncweb.so").exists(),
    reason="needs an engine installed with web/deploy/install_engine.sh",
)
@pytest.mark.parametrize("chart", CHARTS)
def test_every_report_works_on_a_new_book(chart, tmp_path):
    prefix, path = Path(os.environ["GNCWEB_GNUCASH"]), tmp_path / "new.gnucash"
    env = reports._environment(tmp_path) | {
        "PYTHONPATH": f"{next(prefix.glob('lib/python3*/site-packages'))}:{Path(__file__).parents[3]}",
        "GSETTINGS_SCHEMA_DIR": str(prefix / "share/glib-2.0/schemas"), "GSETTINGS_BACKEND": "memory",
    }
    subprocess.run([sys.executable, "-m", "web.engine.new_book", path, "--chart", chart],
                   env=env, check=True, capture_output=True, timeout=60)
    with closing(sqlite3.connect(path)) as db:
        account = db.execute("SELECT guid FROM accounts WHERE account_type = 'BANK'").fetchone()[0]
    check_empty_statements(path)
    for report, spec in REPORTS.items():
        needs = {option.id for option in spec.options if option.required}
        if needs - {"account"}:
            continue  # a new book has no customer, vendor, invoice or budget to choose
        html = asyncio.run(run_report(path, report, {"account": account} if needs else {}))
        assert len(cells(html)) > 1 and not re.search(r"(?i)error|#[ft]\b|\bnan\b", " ".join(cells(html))), report
        assert "Options panel" not in html and "Edit report options" not in html
        if report in ("account_summary", "general_journal"):
            assert note(html) == "There is nothing to show for the dates and accounts you chose."
        elif report in ("general_ledger", "transaction_report", "reconcile_report"):
            assert "There are no transactions for the dates and accounts you chose." in html
            assert len(re.findall("General Ledger", html[html.index("<body>"):])) == (report == "general_ledger")
        else:
            assert note(html) is None, report


def test_awkward_equity_leaves_closing_entries_out(run_awkward, awkward):
    before = awkward[1]["before_closing"]["2025-06-30"]
    earned = -before["sales"] - dollars(before, "rent", "supplies", "travel")
    html = run_awkward("equity_statement", YEAR)
    assert amounts(html, "Net income for Period") == [earned]
    # Nobody put money in or took any out this year. The two closing entries are not that.
    assert before["retained"] == 0 and awkward[1]["balances"]["2025-06-30"]["retained"] != 0
    assert amounts(html, "Investments for Period") == [0]
    assert amounts(html, "Withdrawals for Period") == [0]


def test_awkward_trial_balance(run_awkward, awkward):
    texts = cells(run_awkward("trial_balance", DAY | {"start": "2024-07-01"}))
    held = awkward[1]["balances"]["2025-06-30"]
    # This report values euros at their average cost, 1.05.
    values = [dollars(held, key, rate=105) for key in held]
    debits, credits = sum(v for v in values if v > 0), -sum(v for v in values if v < 0)
    assert debits == credits
    assert [cents(text) for text in texts[-2:]] == [debits, credits]


def test_awkward_cash_flow(run_awkward, awkward):
    start, end = (awkward[1]["balances"][day] for day in ("2024-06-30", "2025-06-30"))
    # The euro ticket is valued at the price nearest its own date, 1.04.
    moved = end["checking"] - start["checking"] + (end["euro"] - start["euro"]) * 104 // 100
    assert amounts(run_awkward("cash_flow", YEAR), "Difference") == [moved]


def test_awkward_aging(run_awkward, awkward):
    held = awkward[1]["balances"]["2025-06-30"]
    html = run_awkward("receivable_aging", DAY)
    # Prepaid, current, 0-30, 31-60, 61-90, 91+ days late, total. Paid later still counts as owed.
    assert amounts(html, "Early \"payer\"") == [-2500, 0, 0, 0, 0, 0, -2500]
    assert amounts(html, "Oakley") == [0, 0, 5000, 0, 0, 0, 5000]
    assert amounts(html, "Smith Brothers") == [0, 7000, 0, 0, 0, 0, 7000]
    assert amounts(html, "O'Brien") == [0, 0, 0, 0, 0, 10000, 10000]
    assert amounts(html, "Total")[-1] == held["receivable"]
    bills = run_awkward("payable_aging", DAY)
    assert amounts(bills, "Paper <Supply> \"Co\"") == [0, 0, 0, 0, 9900, 0, 9900]
    assert amounts(bills, "Total") == [0, 3000, 0, 0, 9900, 0, -held["payable"]]


def test_aging_includes_an_inactive_customer_who_still_owes(run_awkward):
    assert amounts(run_awkward("receivable_aging", DAY), "Gone away") == [0, 0, 0, 0, 0, 4000, 4000]


def test_punctuation_does_not_change_the_order(run_awkward):
    names = ["Early \"payer\"", "Gone away", "O'Brien", "Oakley", "Smith & Sons", "Smith Brothers"]
    texts = cells(run_awkward("receivable_aging", DAY))
    assert [text for text in texts if text in names] == names


def test_awkward_names_are_shown_as_typed(run_awkward, awkward):
    names = awkward[1]["names"]
    texts = cells(run_awkward("trial_balance", DAY)) + cells(run_awkward("income_statement", YEAR))
    for key in ("euro", "tax", "retained", "sales", "rent", "supplies", "travel"):
        assert names[key] in texts, key


# Requests


def test_catalogue_describes_every_report(facts):
    listed = json.loads(json.dumps(catalogue(date(2025, 6, 30))))
    assert [item["id"] for item in listed] == list(REPORTS) and len(listed) == 17
    for item in listed:
        # What a form would send back untouched must be accepted.
        options = {option["id"]: "0" * 32 if option["required"] else option["default"]
                   for option in item["options"]}
        assert build_request(item["id"], options)["template"]
        for option in item["options"]:
            assert option["label"] and option["type"]
            assert (option["type"] == "choice") == bool(option["choices"])


def test_a_period_defaults_to_the_fiscal_year(run_awkward):
    # This book's year ends on 30 June, and says so.
    for report, day, option, year in (
        ("income_statement", "2025-06-30", "end", "2024-07-01"),
        ("income_statement", "2025-07-31", "end", "2025-07-01"),
        ("trial_balance", "2025-06-30", "date", "2024-07-01"),
    ):
        assert run_awkward(report, {option: day}) == run_awkward(report, {option: day, "start": year})
    html = run_awkward("balance_sheet", DAY | {"compare": "YearDelta"})
    assert [text for text in cells(html) if re.fullmatch(r"\d{4}-\d\d-\d\d", text)] == ["2025-06-30", "2024-06-30"]


@pytest.mark.parametrize("fiscal, day, start, last_end", [
    ("01-01", "2025-06-30", "2025-01-01", "2024-12-31"),
    ("07-01", "2025-06-30", "2024-07-01", "2024-06-30"),
    ("07-01", "2025-07-01", "2025-07-01", "2025-06-30"),
    ("03-01", "2024-02-29", "2023-03-01", "2023-02-28"),
    ("03-01", "2024-12-31", "2024-03-01", "2024-02-29"),
])
def test_fiscal_year_dates_in_forms(fiscal, day, start, last_end):
    listed = {item["id"]: {option["id"]: option["default"] for option in item["options"]}
              for item in catalogue(date.fromisoformat(day), fiscal)}
    assert listed["income_statement"]["start"] == listed["general_journal"]["start"] == start
    assert listed["income_statement"]["end"] == day
    assert listed["balance_sheet"]["start"] == last_end


def test_every_choice_is_accepted_by_gnucash(run):
    for report, option, value in (
        (report, option.id, value)
        for report, spec in REPORTS.items() for option in spec.options
        for value, _ in option.choices if value != option.default
    ):
        assert "<table" in run(report, **{option: value}), (report, option, value)


@pytest.mark.parametrize("report, options, code, field", [
    ("nope", {}, "not_found", "report"),
    (["x"], {}, "not_found", "report"),
    ("balance_sheet", {"Display / CSS": "x"}, "invalid", "Display / CSS"),
    ("balance_sheet", {"date": "today"}, "invalid", "date"),
    ("balance_sheet", {"date": "2025-02-30"}, "invalid", "date"),
    ("balance_sheet", {"date": 20250630}, "invalid", "date"),
    ("balance_sheet", {"depth": '(system "id")'}, "invalid", "depth"),
    ("balance_sheet", {"depth": 3}, "invalid", "depth"),
    ("balance_sheet", {"show_zero": "yes"}, "invalid", "show_zero"),
    ("balance_sheet", {"accounts": ["x"]}, "invalid", "accounts"),
    ("balance_sheet", {"accounts": "0" * 32}, "invalid", "accounts"),
    ("balance_sheet", {"currency": "usd"}, "invalid", "currency"),
    ("income_statement", {"start": "2025-02-01", "end": "2025-01-01"}, "invalid", "start"),
    ("income_statement", {"start": "1950-01-01", "end": "2025-01-01", "compare": "MonthDelta"},
     "invalid", "compare"),
    ("invoice", {}, "invalid", "invoice"),
    ("invoice", {"invoice": "0" * 32, "title": "x" * 501}, "invalid", "title"),
    ("invoice", {"invoice": "0" * 32, "title": "a\x00b"}, "invalid", "title"),
    ("customer_report", {"customer": "../../etc/passwd"}, "invalid", "customer"),
])
def test_bad_requests_are_refused_before_anything_runs(report, options, code, field):
    with pytest.raises(ReportError) as caught:
        asyncio.run(run_report("/nonexistent", report, options))
    assert (caught.value.code, caught.value.field) == (code, field)


@pytest.mark.parametrize("report, field", [
    ("invoice", "invoice"), ("customer_report", "customer"), ("vendor_report", "vendor"),
    ("budget_report", "budget"), ("reconcile_report", "account"),
])
def test_unknown_ids_are_not_found(report, field, run):
    with pytest.raises(ReportError) as caught:
        run(report, **{field: "0" * 32})
    assert (caught.value.code, caught.value.field) == ("not_found", field)


def test_limits(book):
    with pytest.raises(ReportError) as caught:
        asyncio.run(run_report(book[0], "balance_sheet", DAY, timeout=0.05))
    assert caught.value.code == "unavailable"
    with pytest.raises(ReportError) as caught:
        asyncio.run(run_report(book[0], "balance_sheet", DAY, memory=100 * 1024 * 1024))
    assert caught.value.code == "engine"


def test_a_list_too_long_to_show_is_refused_not_cut(run, monkeypatch):
    html = run("general_ledger")
    size = len(re.findall("<t[dh][ >]", html))
    monkeypatch.setattr(reports, "MAX_CELLS", size)
    assert run("general_ledger") == html
    monkeypatch.setattr(reports, "MAX_CELLS", size - 1)
    with pytest.raises(ReportError) as caught:
        run("general_ledger")
    assert caught.value.code == "invalid"
    assert caught.value.message == (
        f"This report is too long to show ({html.count('<tr')} lines). "
        "Try a shorter period or fewer accounts."
    )


def test_running_out_of_memory_says_what_to_do(book, monkeypatch):
    async def full(*args):
        return 1, "GC Warning: Out of Memory! Heap size: 72 MiB. Returning NULL!"

    monkeypatch.setattr(reports, "_execute", full)
    with pytest.raises(ReportError) as caught:
        asyncio.run(run_report(book[0], "general_ledger", PERIOD))
    assert caught.value.code == "engine" and "shorter period" in caught.value.message


def test_cancelling_stops_the_process(book, monkeypatch):
    started = []
    real = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        started.append(await real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)

    async def go():
        task = asyncio.create_task(run_report(book[0], "balance_sheet", DAY))
        while not started and not task.done():
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert started[0].returncode == -9
    assert not Path(f"/proc/{started[0].pid}").exists()


def test_cancelling_waits_for_the_copy(monkeypatch):
    started, finished = threading.Event(), []

    def slow(book_path, folder, request):
        started.set()
        time.sleep(0.2)
        (folder / "book.gnucash").write_text("private")
        finished.append(folder)

    monkeypatch.setattr(reports, "_prepare", slow)

    async def go():
        task = asyncio.create_task(run_report("unused", "balance_sheet", DAY))
        await asyncio.to_thread(started.wait)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert finished and not finished[0].exists()


def test_changes_beside_the_book_are_never_missed(book, tmp_path, monkeypatch):
    live, link = tmp_path / "live.gnucash", tmp_path / "link.gnucash"
    live.write_bytes(book[0].read_bytes())
    link.symlink_to(live)

    def refused(path):
        with pytest.raises(ReportError) as caught:
            asyncio.run(run_report(path, "balance_sheet", DAY))
        return caught.value.code == "engine" and "finished snapshot" in str(caught.value.__cause__)

    for suffix in ("-wal", "-journal"):
        beside = Path(f"{live}{suffix}")
        beside.write_bytes(b"")
        assert "Checking" in cells(asyncio.run(run_report(link, "balance_sheet", DAY)))
        beside.write_bytes(b"x")
        assert refused(live) and refused(link)
        beside.unlink()

    copy = shutil.copyfile
    for write in (lambda: Path(f"{live}-wal").write_bytes(b"x"), lambda: os.utime(live, (1, 1))):
        def slow(source, target):
            copy(source, target)
            write()
        monkeypatch.setattr(reports.shutil, "copyfile", slow)
        assert refused(live)
        Path(f"{live}-wal").unlink(missing_ok=True)


def test_accounts_with_the_same_full_name_stay_apart(awkward, tmp_path):
    ids, held = awkward[1]["accounts"], awkward[1]["before_closing"]["2025-06-30"]
    path = tmp_path / "names.gnucash"
    path.write_bytes(awkward[0].read_bytes())
    with closing(sqlite3.connect(path)) as db:
        for key, name in (("rent", "Office:Rent"), ("travel", "Office"), ("supplies", "Rent"),
                          ("checking", "St. Mary.Bank"), ("retained", "全角：")):
            db.execute("UPDATE accounts SET name = ? WHERE guid = ?", (name, ids[key]))
        db.execute("UPDATE accounts SET parent_guid = ? WHERE guid = ?", (ids["travel"], ids["supplies"]))
        db.commit()
    before = {"start": "2024-07-01", "end": "2025-06-29"}
    for report in ("general_ledger", "transaction_report"):
        texts = cells(asyncio.run(run_report(path, report, before)))
        for key, name in (("rent", "Office:Rent"), ("supplies", "Rent")):
            totals = [cents(texts[at + 1]) for at, text in enumerate(texts) if text == f"Total For {name}"]
            assert totals == [held[key]], (report, name)
    texts = cells(asyncio.run(run_report(path, "cash_flow", before)))
    assert "Assets:St. Mary.Bank" in " ".join(texts) and texts.count("Expenses:Office:Rent") == 2
    assert {"全角：", "Office:Rent"} <= set(cells(asyncio.run(run_report(path, "trial_balance", DAY))))


def test_wal_books(book, facts, tmp_path):
    live = tmp_path / "live.gnucash"
    live.write_bytes(book[0].read_bytes())
    folder = tmp_path / "snapshots"
    folder.mkdir()
    snapshot = folder / "snapshot.gnucash"
    with closing(sqlite3.connect(live)) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("UPDATE accounts SET name = 'Main bank' WHERE name = 'Checking'")
        db.commit()
        # The live book has changes in its -wal file, so it is refused, not half read.
        with pytest.raises(ReportError) as caught:
            asyncio.run(run_report(live, "balance_sheet", DAY))
        assert caught.value.code == "engine"
        with closing(sqlite3.connect(snapshot)) as target:
            db.backup(target)
    assert snapshot.read_bytes()[18] == 2  # still marked as WAL
    folder.chmod(0o555)
    try:
        html = asyncio.run(run_report(snapshot, "balance_sheet", DAY))
        assert os.listdir(folder) == [snapshot.name]
    finally:
        folder.chmod(0o755)
    assert "Main bank" in cells(html)
    assert amounts(html, "Total For Asset") == [assets(facts)]


def test_a_missing_or_broken_book_is_reported(tmp_path):
    broken = tmp_path / "broken"
    broken.write_text("not a database")
    for path in (tmp_path / "missing", broken):
        with pytest.raises(ReportError) as caught:
            asyncio.run(run_report(path, "balance_sheet", DAY))
        assert caught.value.code == "engine"


def test_a_statement_that_fails_while_loading_stops_the_report(book, requests, tmp_path):
    """The engine goes on without the answer, and the page looks whole."""
    path = tmp_path / "book.gnucash"
    shutil.copyfile(book[0], path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("DROP TABLE taxtables;"
                         "CREATE VIEW taxtables AS SELECT abs(-9223372036854775808) guid")
    with pytest.raises(ReportError, match="Part of this book could not be read"):
        asyncio.run(run_report(path, "balance_sheet", requests["balance_sheet"]))
