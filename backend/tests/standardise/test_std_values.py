"""Value checks and normalisers."""
import datetime

import pytest

from src.standardise import values


@pytest.mark.parametrize("text, expected", [("1.5", 1.5), (" 2 ", 2.0), ("1,5", 1.5), ("-0.4", -0.4), ("1e2", 100.0)])
def test_parse_number(text, expected):
    assert values.parse_number(text) == expected


@pytest.mark.parametrize("text", ["abc", "", "1.2.3", "nan", "inf", "1,2,3", "12 ng", "1_000", "1_0.5"])
def test_parse_number_rejects(text):
    with pytest.raises(ValueError):
        values.parse_number(text)


def test_format_number_keeps_six_significant_digits():
    assert values.format_number(1.8) == "1.8"
    assert values.format_number(0.41406) == "0.41406"
    assert values.format_number(1234.56789) == "1234.57"


@pytest.mark.parametrize("text, code", [
    ("M", "male"), ("male", "male"), ("Male", "male"), ("1", "male"), ("F", "female"), ("female", "female"),
    ("2", "female"), (" f ", "female"), ("0", "unknown"), ("9", "unknown"), ("unknown", "unknown"),
])
def test_normalise_sex(text, code):
    assert values.normalise_sex(text) == code


@pytest.mark.parametrize("text", ["x", "3", "other", ""])
def test_normalise_sex_unknown_text(text):
    assert values.normalise_sex(text) is None


@pytest.mark.parametrize("text, expected, assumed", [
    ("2024-01-31", datetime.date(2024, 1, 31), False),
    ("2024/01/31", datetime.date(2024, 1, 31), False),
    ("31-01-2024", datetime.date(2024, 1, 31), False),
    ("31 Jan 2024", datetime.date(2024, 1, 31), False),
    ("05 Mar 1980", datetime.date(1980, 3, 5), False),
    ("12-12-2024", datetime.date(2024, 12, 12), False),   # the same either way
    ("31/01/2024", datetime.date(2024, 1, 31), False),    # only one reading is possible
    ("01/31/2024", datetime.date(2024, 1, 31), False),
])
def test_parse_date(text, expected, assumed):
    assert values.parse_date(text) == (expected, assumed)


def test_an_ambiguous_date_is_never_guessed():
    with pytest.raises(values.AmbiguousDate):
        values.parse_date("03/04/2021")
    assert values.parse_date("03/04/2021", "dmy") == (datetime.date(2021, 4, 3), True)
    assert values.parse_date("03/04/2021", "mdy") == (datetime.date(2021, 3, 4), True)
    assert values.parse_date("2021-03-04", "mdy") == (datetime.date(2021, 3, 4), False)     # not order dependent


@pytest.mark.parametrize("texts, order", [
    (["31/01/2021", "03/04/2021"], "dmy"), (["01/31/2021", "03/04/2021"], "mdy"),
    (["03/04/2021", "05/06/2021"], "ambiguous"), (["31/01/2021", "01/31/2021"], "ambiguous"),
    (["12-12-2021", "2021-03-04", "5 Mar 1980"], None), ([], None),
])
def test_date_order_is_inferred_per_column(texts, order):
    assert values.date_order(texts) == order


@pytest.mark.parametrize("text", ["31-02-2024", "2024-13-01", "yesterday", "1/2/24", "", "31 Foo 2024"])
def test_parse_date_rejects(text):
    with pytest.raises(ValueError):
        values.parse_date(text)


def test_an_ambiguous_comma_number_is_never_guessed():
    with pytest.raises(values.AmbiguousNumber):
        values.parse_number("1,234")
    assert values.parse_number("1,234", "decimal") == 1.234
    assert values.parse_number("1,234", "thousands") == 1234.0
    assert values.parse_number("1,5") == 1.5 and values.parse_number("0,123") == 0.123
    assert values.parse_number("1,234,567") == 1234567.0
    assert values.parse_number("1,234.5") == 1234.5 and values.parse_number("1.234,5") == 1234.5
    assert values.parse_number("-12.345") == -12.345
    with pytest.raises(ValueError):
        values.parse_number("1,5", "thousands")
    with pytest.raises(ValueError):
        values.parse_number("1,234,567", "decimal")


@pytest.mark.parametrize("texts, style", [
    (["1,5", "2"], "decimal"), (["1,234", "1,5"], "decimal"), (["1.234,5", "3"], "decimal"),
    (["1,234,567", "1,234"], "thousands"), (["1,234.5", "9,876"], "thousands"),
    (["1,234", "2,500"], "ambiguous"), (["1,5", "1,234,567"], "ambiguous"),
    (["1.5", "22", "-3"], None), ([], None),
])
def test_the_comma_style_is_inferred_per_column(texts, style):
    assert values.number_comma_style(texts) == style
