"""Value checks and normalisers: numbers, sex codes, dates. Pure functions, no database."""
from __future__ import annotations

import datetime
import math
import re

__all__ = ["parse_number", "number_comma_style", "normalise_sex", "parse_date", "date_order", "format_number",
           "AmbiguousNumber", "AmbiguousDate", "date_parts", "AMBIGUITY_CHOICES", "SEX_CODES", "ISSUE_LABELS"]

SEX_CODES = ("male", "female", "unknown")
_SEX = {
    "m": "male", "male": "male", "man": "male", "boy": "male", "1": "male",
    "f": "female", "female": "female", "woman": "female", "girl": "female", "2": "female",
    "u": "unknown", "unknown": "unknown", "0": "unknown", "9": "unknown",
}
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun",
                                           "jul", "aug", "sep", "oct", "nov", "dec"))}
_YMD = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_D_MON_Y = re.compile(r"^(\d{1,2})[ -]([A-Za-z]{3,9})[ -](\d{4})$")

ISSUE_LABELS = {
    "not_a_number": "Not a number",
    "negative": "Negative concentration",
    "below_range": "Below the plausible range",
    "above_range": "Above the plausible range",
    "unknown_code": "Code not recognised",
    "bad_date": "Not a date",
    "date_out_of_range": "Date outside the plausible range",
    "unknown_unit": "Unit not recognised or not convertible",
    "ambiguous_number": "Commas could be decimal or thousands separators",
    "ambiguous_date": "Day and month could be either way round",
}
# what the user may decide for the two ambiguity kinds (value, label); everything else: missing, drop, keep
AMBIGUITY_CHOICES = {
    "ambiguous_number": (("decimal", "Decimal comma"), ("thousands", "Thousands separator"),
                         ("missing", "Set missing")),
    "ambiguous_date": (("day_first", "Day first"), ("month_first", "Month first"), ("missing", "Set missing")),
}
_NUMBER_SHAPE = re.compile(r"^[+-]?\d[\d.,]*$")
_THOUSANDS_COMMA = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_THOUSANDS_DOT = re.compile(r"^[+-]?\d{1,3}(\.\d{3})+,\d+$")


class AmbiguousNumber(ValueError):
    """A comma that could be a decimal or a thousands separator (1,234)."""


class AmbiguousDate(ValueError):
    """A day-month-year date whose first two parts could be either day or month (03/04/2021)."""


def _comma_kind(s):
    """How one text uses commas: None (no comma or not number-shaped), decimal, thousands or ambiguous."""
    if "," not in s or not _NUMBER_SHAPE.match(s):
        return None
    if "." in s:
        return "thousands" if s.rindex(".") > s.rindex(",") else "decimal"
    if s.count(",") > 1:
        return "thousands"
    whole, _, after = s.lstrip("+-").partition(",")
    return "ambiguous" if len(after) == 3 and whole != "0" and len(whole) <= 3 else "decimal"


def number_comma_style(texts):
    """How a column writes commas: "decimal", "thousands", "ambiguous" (not decidable from the values) or None.

    Evidence for a decimal comma: 1,5 or 1.234,5. For a thousands comma: 1,234,567 or 1,234.5. A column whose
    only comma values are of the form 1,234 is ambiguous, and so is one that shows both kinds of evidence.
    """
    kinds = {_comma_kind(str(t).strip()) for t in texts} - {None}
    if not kinds:
        return None
    if {"decimal", "thousands"} <= kinds:
        return "ambiguous"
    if "decimal" in kinds:
        return "decimal"
    return "thousands" if "thousands" in kinds else "ambiguous"


def parse_number(text, comma=None) -> float:
    """A float from '1.5', '1,5' (decimal comma) or '1,234,567'. ValueError for anything else, including nan,
    inf and underscores. ``comma`` is "decimal" or "thousands" for the whole column; with None a comma that
    could be either (1,234) raises AmbiguousNumber instead of being guessed."""
    s = str(text).strip()
    if "_" in s:
        raise ValueError("not a number")
    if "," in s:
        kind = _comma_kind(s)
        if kind is None:
            raise ValueError("not a number")
        if kind == "ambiguous":
            if comma is None:
                raise AmbiguousNumber(s)
            kind = comma
        elif comma is not None and kind != comma:
            raise ValueError("not a number")
        if kind == "thousands":
            if not _THOUSANDS_COMMA.match(s):
                raise ValueError("not a number")
            s = s.replace(",", "")
        else:
            if "." in s and not _THOUSANDS_DOT.match(s):
                raise ValueError("not a number")
            if s.count(",") != 1:
                raise ValueError("not a number")
            s = s.replace(".", "").replace(",", ".")
    value = float(s)
    if not math.isfinite(value):
        raise ValueError("not finite")
    return value


def format_number(value: float) -> str:
    return f"{value:.6g}"


def normalise_sex(text):
    """'male', 'female' or 'unknown'; None when the text is not a known code."""
    return _SEX.get(str(text).strip().lower())


def date_parts(text):
    m = _DMY.match(str(text).strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def date_order(texts):
    """The order of day-month-year dates in a column: "dmy", "mdy", "ambiguous" or None (none depend on it).

    Read from the values: a first part above 12 can only be a day, a second part above 12 only a day too
    (so the order is month first). Neither, or both, cannot be decided and the user has to say.
    """
    day_first = month_first = unclear = False
    for t in texts:
        parts = date_parts(t)
        if parts is None:
            continue
        a, b, _ = parts
        day_first |= a > 12
        month_first |= b > 12
        unclear |= a <= 12 and b <= 12 and a != b
    if day_first and month_first:
        return "ambiguous"
    if day_first:
        return "dmy"
    if month_first:
        return "mdy"
    return "ambiguous" if unclear else None


def parse_date(text, order=None):
    """(date, order_was_needed). Reads 2024-01-31, 2024/01/31, 31-01-2024, 31 Jan 2024.

    A day-month-year date whose two first parts could both be a month (03/04/2021) needs ``order``
    ("dmy" or "mdy", decided for the whole column); without it AmbiguousDate is raised. The second
    value is True when the order decided the reading. ValueError otherwise.
    """
    s = str(text).strip()
    m = _YMD.match(s)
    if m:
        return datetime.date(int(m[1]), int(m[2]), int(m[3])), False
    m = _DMY.match(s)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        needed = a <= 12 and b <= 12 and a != b
        if order is None:
            if needed:
                raise AmbiguousDate(s)
            order = "dmy" if a > 12 else "mdy" if b > 12 else "dmy"
        d, mo = (a, b) if order == "dmy" else (b, a)
        return datetime.date(y, mo, d), needed
    m = _D_MON_Y.match(s)
    if m and m[2][:3].lower() in _MONTHS:
        return datetime.date(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1])), False
    raise ValueError("not a date")
