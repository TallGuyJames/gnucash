"""The file readers, called directly and through the limited child process."""
import asyncio
import json
import subprocess
import sys

import pytest

from web.api.child import READER, read_statement
from web.api.errors import ApiError
from web.importers import csvfile, ofx, qif
from web.importers.common import ParseError, amount, dates, decimal_mark, decode

from .files import JANUARY
from .files import ofx as make_ofx


def rows(parsed, position=0):
    return [(r["date"], r["amount"], r["description"]) for r in parsed["statements"][position]["rows"]]


@pytest.mark.parametrize("text, mark, result", [
    ("60", ".", "60.00"), ("-60.5", ".", "-60.50"), ("+1,234.56", ".", "1234.56"),
    ("1.234,56", ",", "1234.56"), ("(12.00)", ".", "-12.00"), ("12.00-", ".", "-12.00"),
    ("$1,000", ".", "1000.00"), ("-$5.00", ".", "-5.00"), ("$-5.00", ".", "-5.00"), ("5.00 DR", ".", "-5.00"),
    ("5.00CR", ".", "5.00"), ("1 234,50 €", ",", "1234.50"), ("\u22127.25", ".", "-7.25"),
    ("USD 12.34", ".", "12.34"), (".5", ".", "0.50"), ("1,00,000.00", ".", "100000.00"), ("-0.00", ".", "0.00"),
    ("0.125", ".", "0.125"), ("1'234.50", ".", "1234.50"),
    ("", ".", None), ("abc", ".", None), ("1e5", ".", None), ("NaN", ".", None), ("inf", ".", None),
    ("1.2.3", ".", None), ("1,2,3", ".", None), ("--5", ".", None), ("-5-", ".", None), ("0x10", ".", None),
    ("1,23.00", ".", None), ("9" * 30, ".", None), ("٣", ".", None), ("$", ".", None), (".", ".", None),
])
def test_amounts(text, mark, result):
    assert amount(text, mark) == result


def test_decimal_mark():
    assert decimal_mark(["1,234.56", "5"]) == "."
    assert decimal_mark(["1.234,56"]) == ","
    assert decimal_mark(["12,5"]) == ","
    assert decimal_mark(["1,234", "2.345"]) is None  # each could be either
    assert decimal_mark(["1,234,567"]) == "."
    with pytest.raises(ParseError):
        decimal_mark(["1.50", "1,50"])


def test_dates():
    assert dates(["01/02/2026", "13/02/2026"]) == (["2026-02-01", "2026-02-13"], False)
    assert dates(["01/02/2026", "02/13/2026"]) == (["2026-01-02", "2026-02-13"], False)
    assert dates(["01/02/2026"])[1] is True
    assert dates(["05/05/2026"]) == (["2026-05-05"], False)
    assert dates(["01/02/2026"], "dmy") == (["2026-02-01"], False)
    assert dates(["2026-01-05T10:33:00", "20260106", "5 Jan 2026", "Jan 5, 2026", "05-JAN-26", "2026/1/7"])[0] == [
        "2026-01-05", "2026-01-06", "2026-01-05", "2026-01-05", "2026-01-05", "2026-01-07"]
    assert dates(["1/25' 6", "1/25'06", "1/25/99"])[0] == ["2006-01-25", "2006-01-25", "1999-01-25"]
    assert dates(["2026-02-30", "", "soon", "0000-01-01", "99/99/9999"])[0] == [None] * 5


def test_encodings():
    assert decode("Café".encode("cp1252")) == "Café"
    assert decode("Café".encode()) == "Café"
    assert decode("\ufeffCafé".encode("utf-16-le")) == "Café"
    assert decode("Café".encode("utf-8-sig"), "cp1252") == "Café"
    with pytest.raises(ParseError):
        decode(b"a\0b")


def test_ofx_sgml():
    parsed = ofx.parse(make_ofx([*JANUARY, ("2026-01-20", "-1.00", "F5", "Caf\u00e9 &amp; Bar <3")]))
    [statement] = parsed["statements"]
    assert rows(parsed) == [("2026-01-05", "-4.50", "CORNER CAFE"), ("2026-01-05", "-4.50", "CORNER CAFE"),
                            ("2026-01-09", "-62.10", "GREEN GROCER"), ("2026-01-15", "2500.00", "EMPLOYER PAY"),
                            ("2026-01-20", "-1.00", "Café & Bar <3")]
    assert [r["fitid"] for r in statement["rows"]] == ["F1", "F2", "F3", "F4", "F5"]
    assert statement["rows"][2]["memo"] == "Card 1234"
    assert statement["bank_id"] == ["999000111", "", "000111222"]
    assert (statement["currency"], statement["ending_balance"], statement["ending_date"]) == (
        "USD", "100.00", "2026-01-31")
    assert statement["name"] == "Checking ending 1222"


XML = """<?xml version="1.0" encoding="UTF-8"?><?OFX OFXHEADER="200" VERSION="211"?>
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR</CURDEF>
<BANKACCTFROM><BANKID>1</BANKID><ACCTID>2</ACCTID><ACCTTYPE>SAVINGS</ACCTTYPE></BANKACCTFROM>
<BANKTRANLIST><STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20260131235959.000[-5:EST]</DTPOSTED><TRNAMT>-12,50</TRNAMT>
<FITID>a</FITID><CHECKNUM>101</CHECKNUM><PAYEE><NAME>Zo\u00eb</NAME><ADDR1>x</ADDR1></PAYEE>
<MEMO><![CDATA[a <b> & c]]></MEMO></STMTTRN></BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1>
<CREDITCARDMSGSRSV1><CCSTMTTRNRS><CCSTMTRS><CURDEF>EUR</CURDEF><CCACCTFROM><ACCTID>3</ACCTID></CCACCTFROM>
<BANKTRANLIST><STMTTRN><DTPOSTED>20260102</DTPOSTED><TRNAMT>-3</TRNAMT><FITID>b</FITID><NAME>Shop</NAME></STMTTRN>
</BANKTRANLIST></CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>"""


def test_ofx_xml_with_two_accounts():
    parsed = ofx.parse(XML.encode())
    assert rows(parsed, 0) == [("2026-01-31", "-12.50", "Zoë")]
    first = parsed["statements"][0]["rows"][0]
    assert (first["memo"], first["num"]) == ("a <b> & c", "101")
    assert rows(parsed, 1) == [("2026-01-02", "-3.00", "Shop")]
    assert parsed["statements"][1]["bank_id"] == ["", "", "3"]


def test_ofx_transactions_that_are_never_closed():
    data = make_ofx(JANUARY).replace(b"</STMTTRN>", b"")
    assert rows(ofx.parse(data)) == rows(ofx.parse(make_ofx(JANUARY)))


def test_ofx_bad_rows_are_shown_not_guessed():
    parsed = ofx.parse(make_ofx([("2026-01-05", "12.3x", "1", "A"), ("2026-13-45", "1.00", "2", "B"),
                                 ("2026-01-06", "1e9", "3", "C"), ("2026-01-07", "5.00", "4", "D")]))
    problems = [r["problem"] for r in parsed["statements"][0]["rows"]]
    assert problems == ["The amount cannot be read.", "The date cannot be read.", "The amount cannot be read.", None]


def test_ofx_reused_ids_are_dropped():
    parsed = ofx.parse(make_ofx([("2026-01-05", "1.00", "X", "A"), ("2026-01-06", "2.00", "X", "B"),
                                 ("2026-01-06", "3.00", "Y", "C"), ("2026-01-07", "4.00", "0", "D")]))
    [statement] = parsed["statements"]
    assert [r["fitid"] for r in statement["rows"]] == ["", "", "Y", ""]
    assert "same id" in statement["warnings"][0]


BOMB = '<!DOCTYPE lolz [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
FILE = '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'


@pytest.mark.parametrize("extra", [BOMB, FILE, FILE.lower()])
def test_ofx_entities_are_refused(extra):
    with pytest.raises(ParseError):
        ofx.parse(XML.replace("<OFX>", extra + "<OFX>").replace("Shop", "&a;").encode())


@pytest.mark.parametrize("data", [
    make_ofx(JANUARY)[:900], make_ofx(JANUARY).split(b"</BANKTRANLIST>")[0], b"OFXHEADER:100\n<OFX></OFX>",
    b"OFXHEADER:100\n<OFX><STMTRS><MEMO><![CDATA[never ends", b"OFXHEADER:100\n" + b"<PAYEE>" * 1000 + b"</OFX>",
])
def test_ofx_damaged(data):
    with pytest.raises(ParseError):
        ofx.parse(data)


QIF = b"""!Option:AutoSwitch
!Account
NHouse
TBank
^
NVisa
TCCard
^
!Clear:AutoSwitch
!Account
NHouse
TBank
^
!Type:Bank
D1/25' 6
T-1,234.56
CX
N101
PLandlord
MRent
LHousing:Rent
^
D1/26' 6
T50.00
PBoth
SFood
$20.00
SFun
$30.00
^
!Account
NVisa
TCCard
^
!Type:CCard
D1/27' 6
U-9.99
T-9.99
PBooks
L[House]
^
!Type:Cat
NFood
E
^
"""


def test_qif():
    parsed = qif.parse(QIF)
    assert parsed["needs"] == []
    house, visa = parsed["statements"]
    assert (house["name"], visa["name"]) == ("House", "Visa")
    assert rows(parsed, 0) == [("2006-01-25", "-1234.56", "Landlord"), ("2006-01-26", "50.00", "Both")]
    assert rows(parsed, 1) == [("2006-01-27", "-9.99", "Books")]
    assert (house["rows"][0]["num"], house["rows"][0]["category"]) == ("101", "Housing:Rent")
    assert visa["rows"][0]["category"] == "House"
    assert any("divided" in text for text in house["warnings"])


def test_qif_asks_when_the_date_could_be_either():
    data = b"!Type:Bank\nD01/02/2026\nT5.00\nPA\n^\n"
    assert qif.parse(data)["needs"] == ["date_format"]
    parsed = qif.parse(data, {"date_format": "dmy"})
    assert (parsed["needs"], rows(parsed)) == ([], [("2026-02-01", "5.00", "A")])
    assert qif.parse(b"!Type:Bank\nD25/12/2026\nT1,234\nPA\n^\n")["needs"] == ["decimal"]


@pytest.mark.parametrize("data", [b"!Type:Invst\nD1/1/26\nNBuy\n^\n", b"!Type:Bank\nD1/25/26\nT5.00\n", b"!Type:Bank\n",
                                  b"!Account\nNx\n^\n"])
def test_qif_damaged_or_wrong_kind(data):
    with pytest.raises(ParseError):
        qif.parse(data)


CSV = b"""Example bank
Account,1234

Date,Description,Debit,Credit,Balance
01/25/2026,"GROCER, GREEN",62.10,,100.00
01/26/2026,PAY,,"2,500.00",2600.00
01/27/2026,FEE,-3.00,,2597.00
Total,,,,x
"""


def test_csv_guesses_columns():
    parsed = csvfile.parse(CSV)
    assert parsed["csv"]["mapping"] == {"delimiter": ",", "skip": 3, "date": 0, "description": 1, "money_out": 2,
                                        "money_in": 3}
    assert rows(parsed)[:3] == [("2026-01-25", "-62.10", "GROCER, GREEN"), ("2026-01-26", "2500.00", "PAY"),
                                ("2026-01-27", "-3.00", "FEE")]
    assert parsed["statements"][0]["rows"][3]["problem"] == "The date cannot be read."


def test_csv_european():
    data = "Datum;Name;Betrag\n25.01.2026;Bäcker;-1.234,50\n26.01.2026;Lohn;10,00\n".encode("cp1252")
    assert rows(csvfile.parse(data)) == [("2026-01-25", "-1234.50", "Bäcker"), ("2026-01-26", "10.00", "Lohn")]


def test_csv_without_headings_needs_a_mapping():
    data = b"2026-01-05,Cafe,4.50\n2026-01-06,Shop,5.50\n"
    parsed = csvfile.parse(data)
    assert parsed["needs"] == ["date"] and parsed["csv"]["preview"][0] == ["2026-01-05", "Cafe", "4.50"]
    parsed = csvfile.parse(data, {"date": 0, "description": 1, "amount": 2, "negate": True})
    assert rows(parsed) == [("2026-01-05", "-4.50", "Cafe"), ("2026-01-06", "-5.50", "Shop")]


@pytest.mark.parametrize("data", [
    b"a," * 200, b'Date,Amount\n2026-01-01,"' + b"9" * 20000, b"Date,Amount\n" + b"2026-01-01,1.00\n" * 6000,
])
def test_csv_oversized(data):
    with pytest.raises(ParseError):
        csvfile.parse(data)


def test_formula_text_is_only_text():
    parsed = csvfile.parse(b'Date,Description,Amount\n2026-01-05,"=cmd|\' /C calc\'!A0",1.00\n')
    assert rows(parsed) == [("2026-01-05", "1.00", "=cmd|' /C calc'!A0")]


# The child process

def child(data, options=None):
    return asyncio.run(read_statement(data, options or {}))


def test_child_reads_each_format():
    assert child(make_ofx(JANUARY))["format"] == "ofx"
    assert child(QIF)["format"] == "qif"
    assert child(CSV)["format"] == "csv"


@pytest.mark.parametrize("data", [
    b" \n", b"%PDF-1.7 x", b"PK\x03\x04aaaa", bytes(range(256)) * 50, b"<html><body>Sign in</body></html>",
    b"\xff\xfe\x00", XML.replace("<OFX>", BOMB + "<OFX>").encode(),
])
def test_child_refuses(data):
    with pytest.raises(ApiError) as caught:
        child(data)
    assert (caught.value.code, caught.value.field) == ("invalid", "file")


def test_child_survives_huge_and_nasty_files():
    big = 20 * 1024 * 1024
    for data in (b"OFXHEADER:100\n<OFX>" + b"<STMTTRN>" * (big // 9), b"OFXHEADER:100\n" + b"<" * big,
                 b"OFXHEADER:100<OFX>" + b"<![CDATA[" * (big // 9), b"!Type:Bank\n" + b"D" * big,
                 b"!Type:Bank\n" + b"T1\n" * (big // 3), b"," * big, b'"' * big, b"1,2\n" * (big // 4)):
        with pytest.raises(ApiError):
            child(data)


def test_child_cannot_write_or_open_anything():
    code = (f"import runpy, sys, io\nsys.argv = ['child', '{{\"options\": {{}}}}']\n"
            f"sys.stdin = io.TextIOWrapper(io.BytesIO(b'x'))\n"
            f"runpy.run_path({str(READER)!r}, run_name='__main__')\n"
            "for path, mode in (('/etc/passwd', 'r'), ('/tmp/x', 'w')):\n"
            "    try: open(path, mode)\n"
            "    except OSError: print('refused')\n"
            "    else: print('opened')\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.count("refused") == 2 and "opened" not in done.stdout
    assert json.loads(done.stdout[:done.stdout.index("refused")])
