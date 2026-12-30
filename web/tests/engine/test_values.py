import random
from fractions import Fraction

import pytest
from gnucash import GncNumeric

from web.engine.errors import OpError
from web.engine.values import (format_amount, format_ratio, parse_amount, parse_date,
                               parse_decimal, parse_text)


@pytest.mark.parametrize("text, fraction, number", [
    ("60.00", 100, 6000), ("60", 100, 6000), ("60.000", 100, 6000), ("0.07", 100, 7),
    ("-0.01", 100, -1), ("+1.10", 100, 110), ("0.29", 100, 29), ("1.15", 100, 115),
    ("4.35", 100, 435), ("2.675", 1000, 2675), ("9007199254740993", 1, 9007199254740993),
    ("90071992547409.93", 100, 9007199254740993), ("-0.00", 100, 0), ("5", 1, 5),
    ("0.12345678", 100000000, 12345678)])
def test_amounts_are_exact(text, fraction, number):
    value = parse_amount(text, fraction)
    assert (value.num(), value.denom()) == (number, fraction)


@pytest.mark.parametrize("bad", [
    "60.005", "-0.001", "", " 1", "1 ", "1,000", "1e3", "NaN", "inf", ".5", "5.", "--1", "1/2",
    "\u0661", "0x10", "1\n", None, 60, 60.0, True, "9" * 18, "9" * 40])
def test_bad_amounts_are_refused(bad):
    with pytest.raises(OpError) as error:
        parse_amount(bad, 100, "value")
    assert (error.value.code, error.value.field) == ("invalid", "value")


def test_every_cent_survives_a_round_trip():
    randomly = random.Random(1)
    for cents in [*range(-1000, 1000), *(randomly.randrange(-10**16, 10**16)
                                         for _ in range(2000))]:
        text = format_amount(GncNumeric(cents, 100), 100)
        assert Fraction(text) == Fraction(cents, 100)
        assert len(text.rsplit(".")[1]) == 2
        assert parse_amount(text, 100).num() == cents


@pytest.mark.parametrize("ratio, text", [
    ((6000, 100, 100), "60.00"), ((60, 1, 100), "60.00"), ((-7, 100, 100), "-0.07"),
    ((5, 1), "5"), ((1, 8, 100), "0.125"), ((1, 3, 100), "1/3"), ((5, -100), "500"),
    ((0, 1, 100), "0.00")])
def test_format(ratio, text):
    assert format_ratio(*ratio) == text


def test_decimals_keep_their_precision():
    assert (parse_decimal("1.2345").num(), parse_decimal("1.2345").denom()) == (12345, 10000)


@pytest.mark.parametrize("bad", ["2026-02-30", "2026-1-1", "01/02/2026", "", None, 20260101,
                                 "0001-01-01", "2026-01-01T00:00"])
def test_bad_dates(bad):
    with pytest.raises(OpError):
        parse_date(bad)


@pytest.mark.parametrize("bad", ["a\0b", "\x1b", "\ud800", 5, ["x"], "x" * 2049])
def test_bad_text(bad):
    with pytest.raises(OpError):
        parse_text(bad, "memo")
