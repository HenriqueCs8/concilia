from datetime import date

import pytest

from concilia.cleaning import format_brl, normalize_text, parse_amount, parse_date


@pytest.mark.parametrize("raw, cents", [
    ("1.234,56", 123456),
    ("R$ 1.234,56", 123456),
    ("-1.234,56", -123456),
    ("1.234,56-", -123456),
    ("1.234,56 D", -123456),
    ("1.234,56 C", 123456),
    ("(99,90)", -9990),
    ("1,234.56", 123456),
    ("1.234", 123400),
    ("12.5", 1250),
    ("0,01", 1),
    (1500, 150000),
    (1499.9, 149990),
])
def test_parse_amount(raw, cents):
    assert parse_amount(raw) == cents


@pytest.mark.parametrize("raw", ["", "abc", None])
def test_parse_amount_rejects_garbage(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


@pytest.mark.parametrize("raw", ["05/10/2026", "05/10/26", "2026-10-05", "05-10-2026", "05.10.2026",
                                 "20261005120000[-3:BRT]", date(2026, 10, 5)])
def test_parse_date(raw):
    assert parse_date(raw) == date(2026, 10, 5)


def test_parse_date_rejects_garbage():
    with pytest.raises(ValueError):
        parse_date("31/02/2026")


def test_normalize_text():
    assert normalize_text("  Pagto. João  Materiais! ") == "PAGTO JOAO MATERIAIS"


def test_format_brl():
    assert format_brl(123456) == "R$ 1.234,56"
    assert format_brl(-5) == "-R$ 0,05"
