"""Statement files and matching: the cases that would put wrong numbers in the book quietly."""
import json
import subprocess
import sys
import time
from decimal import Decimal

import pytest

from web.api.child import READER
from web.importers import common, csvfile

from .files import ofx

HEAD = "Date,Description,Amount\n"


def limited(data, **options):
    """Read a file exactly as the server does, in the limited process."""
    done = subprocess.run([sys.executable, "-I", str(READER), json.dumps({"options": options})],
                          input=data, capture_output=True, env={})
    assert done.returncode == 0, done.stderr.decode()
    return json.loads(done.stdout)


def rows(parsed):
    return [(r["date"], r["amount"], r["description"]) for r in parsed["statements"][0]["rows"]]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_encodings_work_inside_the_limits(encoding):
    """The limited process cannot open files, so it must load every decoder beforehand."""
    parsed = limited((HEAD + "2026-01-05,Café Zoë,-4.50\n").encode(encoding))
    assert rows(parsed) == [("2026-01-05", "-4.50", "Café Zoë")]


def test_utf_16_big_endian_and_latin_1_inside_the_limits():
    assert rows(limited(b"\xfe\xff" + (HEAD + "2026-01-05,Café,-4.50\n").encode("utf-16-be")))[0][2] == "Café"
    data = ofx([("2026-01-05", "-4.50", "A", "Café")]).replace(b"CHARSET:1252", b"CHARSET:ISO-8859-1")
    assert rows(limited(data)) == [("2026-01-05", "-4.50", "Café")]


def test_european_file_inside_the_limits():
    data = "Datum;Text;Betrag\n05.01.2026;Bäcker;-1.234,56\n25.01.2026;Lohn;2.000,00\n".encode("cp1252")
    assert rows(limited(data)) == [("2026-01-05", "-1234.56", "Bäcker"), ("2026-01-25", "2000.00", "Lohn")]


def test_quoted_newlines_stay_in_one_row():
    data = HEAD + '2026-01-05,"First line\nsecond ""line"", end",-4.50\n2026-01-06,Next,1.00\n'
    assert rows(limited(data.encode())) == [("2026-01-05", "-4.50", 'First line second "line", end'),
                                            ("2026-01-06", "1.00", "Next")]


def test_5000_rows_add_up_to_the_cent():
    lines = [f"2026-{n % 12 + 1:02}-{n % 28 + 1:02},Shop {n},{'' if n % 3 else '-'}{n * 7 % 9999}.{n % 100:02}"
             for n in range(5000)]
    amounts = [Decimal(each["amount"]) for each in limited((HEAD + "\n".join(lines)).encode())["statements"][0]["rows"]]
    assert len(amounts) == 5000
    assert sum(amounts) == sum(Decimal(line.rsplit(",", 1)[1]) for line in lines)


def test_dates_that_point_both_ways_are_asked_about():
    # Two dates can only be day first and one only month first. A majority is still a guess.
    assert common.dates(["13/01/2026", "14/01/2026", "01/15/2026"])[1]
    # An unreadable date says nothing about the order.
    found, ask = common.dates(["13/01/2026", "02/01/2026", "Total"])
    assert (found, ask) == (["2026-01-13", "2026-01-02", None], False)


def test_two_digit_years_that_may_come_first_are_asked_about():
    assert common.dates(["26/01/05", "26/01/06"])[1]  # not 26 January 2005 and 2006
    assert common.dates(["26/01/05", "26/01/06"], "ymd") == (["2026-01-05", "2026-01-06"], False)
    assert common.dates(["15/01/26", "16/01/26"]) == (["2026-01-15", "2026-01-16"], False)
    assert common.dates(["01/15/26", "01/16/26"]) == (["2026-01-15", "2026-01-16"], False)


def test_mixed_signs_in_the_money_out_column_are_pointed_out():
    def warned(*debits):
        text = "Date,Description,Debit,Credit\n" + "".join(f"2026-01-05,x,{debit},\n" for debit in debits)
        return "refund" in "".join(csvfile.parse(text.encode())["statements"][0]["warnings"])
    assert warned("20.00", "-5.00")
    assert not warned("-20.00", "-5.00")  # this bank writes money out as negative
    assert not warned("20.00", "5.00", "0.00")


def test_the_same_row_twice_with_one_bank_id_is_pointed_out():
    parsed = csvfile.parse(b"Date,Description,Amount,FITID\n" + b"2026-01-05,Cafe,-4.50,X1\n" * 2)
    assert len(rows(parsed)) == 2
    assert "same id" in parsed["statements"][0]["warnings"][0]


# Against a real book

def line(number, day, value, fitid="", text="CORNER CAFE", **extra):
    return {"row": number, "date": day, "amount": value, "description": text, "fitid": fitid} | extra


def add(small, *lines, draft="d1", **extra):
    full = [{"action": "add", "account_id": small.ids["Food"], "match_id": None} | each for each in lines]
    return small("import.confirm", id=small.ids["Checking"], draft_id=draft, rows=full, **extra)["created"]


def test_a_reused_bank_id_does_not_hide_a_new_payment(small):
    """Some banks number each statement from 1, and a subscription costs the same every month."""
    add(small, line(0, "2026-01-05", "-9.99", "1"))
    [item] = small("import.prepare", id=small.ids["Checking"], rows=[line(0, "2026-02-05", "-9.99", "1")])["items"]
    assert item["match"]["kind"] == "changed"  # a person decides
    [item] = small("import.prepare", id=small.ids["Checking"], rows=[line(0, "2026-01-05", "-9.99", "1")])["items"]
    assert item["match"]["kind"] == "imported"


def test_a_moved_transaction_is_still_the_imported_one(small):
    """Its date in the book was corrected later. The statement's date is remembered."""
    split = add(small, line(0, "2026-01-05", "-9.99", "A"))[0]
    shown = small("transactions.get", id=split["transaction_id"])
    small("transactions.update", id=shown["id"], version=shown["version"], date="2026-01-25")
    [item] = small("import.prepare", id=small.ids["Checking"], rows=[line(0, "2026-01-05", "-9.99", "A")],
                   posted={split["split_id"]: "2026-01-05"})["items"]
    assert item["match"]["kind"] == "imported"


def test_hand_worked_card_statement(small):
    """Owed 100.00. Bought 40.00 and 25.50, returned 5.50, paid 100.00. Owes 60.00."""
    card = small.ids["Visa"]
    splits = [small.add(day, value, other, account="Visa") for day, value, other in (
        ("2025-12-31", "-100.00", "Opening"), ("2026-01-03", "-40.00", "Food"), ("2026-01-09", "-25.50", "Food"),
        ("2026-01-12", "5.50", "Food"), ("2026-01-20", "100.00", "Checking"))]
    small("reconcile.finish", id=card, statement_date="2025-12-31", ending_balance="-100.00", split_ids=splits[:1])
    voided = small.add("2026-01-21", "-70.00", account="Visa")
    owner = next(t for t in small("transactions.list", limit=1000)["items"]
                 if any(s["id"] == voided for s in t["splits"]))
    small("transactions.void", id=owner["id"], version=owner["version"], reason="Entered twice")
    view = small("reconcile.status", id=card, statement_date="2026-01-31", ending_balance="-60.00",
                 marks=dict.fromkeys(splits[1:], True))
    assert (view["starting_balance"], view["cleared_balance"], view["difference"]) == ("-100.00", "-60.00", "0.00")
    assert voided not in {item["split_id"] for item in view["items"]}
    small("reconcile.finish", id=card, statement_date="2026-01-31", ending_balance="-60.00", split_ids=splits[1:])
    small.reopen()
    assert small("accounts.get", id=card)["reconciled_balance"] == "-60.00"


def test_hand_worked_loan_statement(small):
    """Borrowed 5000.00, paid 300.00 of which 20.00 was interest. Owes 4720.00."""
    loan = small("accounts.create", name="Loan", type="LIABILITY")["id"]
    small.ids["Loan"] = loan
    splits = [small.add("2026-01-01", "-5000.00", "Checking", account="Loan"),
              small.add("2026-01-31", "280.00", "Checking", account="Loan")]
    small.add("2026-01-31", "-20.00", "Fees")
    small("reconcile.finish", id=loan, statement_date="2026-01-31", ending_balance="-4720.00", split_ids=splits)
    assert small("accounts.get", id=loan)["reconciled_balance"] == "-4720.00"


def test_two_statements_with_one_date_are_undone_together(small):
    a, b = small.add("2026-01-05", "100.00", "Pay"), small.add("2026-01-06", "50.00", "Pay")
    checking = small.ids["Checking"]
    for ending, split in (("100.00", a), ("150.00", b)):
        small("reconcile.finish", id=checking, statement_date="2026-01-31", ending_balance=ending, split_ids=[split])
    [past] = small("reconcile.history", id=checking)["items"]
    assert (past["count"], past["reconciled_balance"]) == (2, "150.00")
    info = small("reconcile.info", id=checking)
    done = small("reconcile.undo", id=checking, statement_date="2026-01-31", version=info["version"])
    assert (done["count"], done["reconciled_balance"], small.flags()) == (2, "0.00", ["c", "c"])


def test_suggest_gives_up_on_very_long_lists(small, monkeypatch):
    """The engine goes one call deeper for each transaction, so a huge list could end the worker."""
    from web.engine import ops_reconcile
    monkeypatch.setattr(ops_reconcile, "MOST_OPEN", 2)
    for value in ("1.00", "2.00", "4.00"):
        small.add("2026-01-05", value, "Pay")
    args = {"id": small.ids["Checking"], "statement_date": "2026-01-31", "ending_balance": "3.00"}
    assert small("reconcile.suggest", **args) == {"split_ids": None}
    monkeypatch.setattr(ops_reconcile, "MOST_OPEN", 3)
    assert len(small("reconcile.suggest", **args)["split_ids"]) == 2


def test_comments_in_an_uploaded_book_are_checked_quickly():
    from web.engine import convert
    start = time.monotonic()
    head = b'<?xml version="1.0" encoding="utf-8" ?>\n' + b"<!-- a -->\n" * 5000
    assert not convert._START.match(head + b"<other>")
    assert convert._START.match(head + b"<gnc-v2\n")
    assert time.monotonic() - start < 2


@pytest.mark.parametrize(("data", "word"), [
    (b" \n", "empty"), (b"%PDF-1.7 x", "not a bank statement"), (b"\xff\xfe\x00", "damaged"),
    (b"<html><body>Sign in</body></html>", "not a bank statement"), (b"PK\x03\x04aaaa", "not a bank statement")])
def test_refusals_come_from_the_reader_and_not_from_a_crash(data, word):
    assert word in limited(data)["error"]
