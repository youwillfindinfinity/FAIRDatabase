"""Value checks and normalisers."""
import datetime

import pytest

from src.standardise import values


@pytest.mark.parametrize("text, expected", [("1.5", 1.5), (" 2 ", 2.0), ("1,5", 1.5), ("-0.4", -0.4), ("1e2", 100.0)])
def test_parse_number(text, expected):
    assert values.parse_number(text) == expected


@pytest.mark.parametrize("text", ["abc", "", "1.2.3", "nan", "inf", "1,2,3", "12 ng"])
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
    ("03-04-2024", datetime.date(2024, 4, 3), True),      # day first, and both parts could be a month
    ("12-12-2024", datetime.date(2024, 12, 12), False),   # the same either way
])
def test_parse_date(text, expected, assumed):
    assert values.parse_date(text) == (expected, assumed)


@pytest.mark.parametrize("text", ["31-02-2024", "2024-13-01", "yesterday", "1/2/24", "", "31 Foo 2024"])
def test_parse_date_rejects(text):
    with pytest.raises(ValueError):
        values.parse_date(text)
