"""Value checks and normalisers: numbers, sex codes, dates. Pure functions, no database."""
from __future__ import annotations

import datetime
import math
import re

__all__ = ["parse_number", "normalise_sex", "parse_date", "format_number", "SEX_CODES", "ISSUE_LABELS"]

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
}


def parse_number(text) -> float:
    """A float from '1.5' or '1,5'. ValueError for anything else, including nan and inf."""
    s = str(text).strip()
    if s.count(",") == 1 and "." not in s:
        s = s.replace(",", ".")
    value = float(s)
    if not math.isfinite(value):
        raise ValueError("not finite")
    return value


def format_number(value: float) -> str:
    return f"{value:.6g}"


def normalise_sex(text):
    """'male', 'female' or 'unknown'; None when the text is not a known code."""
    return _SEX.get(str(text).strip().lower())


def parse_date(text):
    """(date, assumed_day_first). Reads 2024-01-31, 2024/01/31, 31-01-2024, 31 Jan 2024.

    A day-month-year date whose two first parts could both be a month (03-04-2024) is read
    day first, and ``assumed_day_first`` is True so the report can say so. ValueError otherwise.
    """
    s = str(text).strip()
    m = _YMD.match(s)
    if m:
        return datetime.date(int(m[1]), int(m[2]), int(m[3])), False
    m = _DMY.match(s)
    if m:
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
        return datetime.date(y, mo, d), (d <= 12 and mo <= 12 and d != mo)
    m = _D_MON_Y.match(s)
    if m and m[2][:3].lower() in _MONTHS:
        return datetime.date(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1])), False
    raise ValueError("not a date")
