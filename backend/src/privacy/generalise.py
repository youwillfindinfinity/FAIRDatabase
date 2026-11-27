"""Suggest and apply generalisations until every combination of quasi-identifiers is shared by at least k rows.

Method: full-domain generalisation followed by suppression. Every quasi-identifier has a ladder of levels (a date goes
exact -> month -> year -> 5-year band -> 10-year band -> removed; a postcode loses characters from the right; a number
is banded). One level is chosen per column for the whole table, rows whose class is still smaller than k are
suppressed (removed), and what remains is k-anonymous (Sweeney 2002, "Achieving k-anonymity privacy protection using
generalization and suppression", International Journal of Uncertainty, Fuzziness and Knowledge-Based Systems 10(5):571-588; the lattice
search follows the idea of Samarati 2001, IEEE TKDE 13(6)). The search tries every combination of levels (at most 4
columns and 20,000 rows: 6^4 combinations, each one vectorised) and prefers, in this order: fewest removed columns,
least average cell loss (each kept row loses its columns' level divided by the last level; a suppressed row loses everything), fewest suppressed rows. It is a heuristic
for a good, explainable choice, not a proof of minimal information loss.

Pure: no database, no Flask, no network. The functions never log or return the data values they are given, except the
generalised text of the rows of the returned table.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from src.standardise.values import AmbiguousDate, date_parts, parse_date

__all__ = ["KINDS", "LEVEL_TEXT", "MAX_COLUMNS", "MAX_ROWS", "LEVELS_FOR", "removed_level", "guess_kind", "transform",
           "Evaluation", "Suggestion", "evaluate", "suggest", "apply_levels", "level_text", "level_loss", "cell_loss"]

KINDS = ("date", "postcode", "number", "category")
MAX_COLUMNS = 4
MAX_ROWS = 20_000
LEVELS_FOR = {"date": 6, "postcode": 6, "number": 4, "category": 2}
LEVEL_TEXT = {
    "date": ("exact date", "year and month (YYYY-MM)", "year (YYYY)", "5-year band", "10-year band", "column removed"),
    "postcode": ("full postcode", "first 4 characters", "first 3 characters", "first 2 characters",
                 "first character", "column removed"),
    "number": ("exact number", "5-unit band", "10-unit band", "column removed"),
    "category": ("exact value", "column removed"),
}
_COMPACT = re.compile(r"\s+")
_NAME_POSTCODE = re.compile(r"post|zip", re.I)


def removed_level(kind) -> int:
    return LEVELS_FOR[kind] - 1


def level_text(kind, level) -> str:
    return LEVEL_TEXT[kind][level]


def level_loss(kind, level) -> float:
    """0 for the exact value, 1 for a removed column."""
    return level / removed_level(kind)


def _band(n: int, width: int) -> str:
    low = n // width * width
    return f"{low}-{low + width - 1}"


def _ymd(text):
    """``(year, month, iso)`` of a date written in one of the platform's formats; None when it cannot be read.

    A day-month-year date whose first two parts could both be a month (03-04-2021) has no safe month: its year is still
    certain, so ``month`` and ``iso`` are None and only the year (and coarser levels) can be used.
    """
    text = str(text).strip()
    try:
        d = parse_date(text)[0]
        return d.year, d.month, d.isoformat()
    except AmbiguousDate:
        parts = date_parts(text)
        return (parts[2], None, None) if parts else None
    except (ValueError, TypeError):
        return None


def transform(kind, level, value) -> str:
    """The generalised text of one value; "" when the value is missing or cannot be read at that level."""
    text = "" if value is None else str(value).strip()
    if level >= removed_level(kind) or not text:
        return ""
    if kind == "date":
        found = _ymd(text)
        if found is None:
            return ""
        year, month, iso = found
        if level == 0:
            return iso or ""
        if level == 1:
            return f"{year:04d}-{month:02d}" if month else ""
        return (None, None, f"{year:04d}", _band(year, 5), _band(year, 10))[level]
    if kind == "postcode":
        compact = _COMPACT.sub("", text)
        return text if level == 0 else compact[:(0, 4, 3, 2, 1)[level]]
    if kind == "number":
        try:
            x = float(text.replace(",", "."))
        except ValueError:
            return ""
        if not math.isfinite(x):                    # "nan", "inf", "1e400": not a number a band can be made of
            return ""
        if level == 0:
            return text
        if abs(x) > 1e15:                           # beyond what a float holds exactly: no honest band
            return ""
        return _band(int(x // 1), (1, 5, 10)[level])
    return text


def guess_kind(name, values) -> str:
    """date, postcode, number or category, from a few of the values (never returned) and the column name."""
    sample = [str(v).strip() for v in values if v not in (None, "")][:200]
    if not sample:
        return "category"
    if sum(_ymd(v) is not None for v in sample) >= 0.9 * len(sample):
        return "date"
    if _NAME_POSTCODE.search(name or ""):
        return "postcode"
    try:
        for v in sample:
            float(v.replace(",", "."))
        return "number"
    except ValueError:
        return "category"


@dataclass(frozen=True)
class Evaluation:
    rows: int
    kept: int
    suppressed: int
    k: int                      # smallest class among the kept rows (0 when nothing is kept)
    classes: int
    removed_columns: int


def _encode(kind, level, values):
    texts = [transform(kind, level, v) for v in values]
    _, inverse = np.unique(np.array(texts, dtype=object).astype(str), return_inverse=True)
    return inverse.astype(np.int64)


def _arrays(columns, kinds, levels):
    """(codes of the columns that still tell rows apart, normalised levels).

    A column whose generalised values are all the same carries no information any more: it counts as removed and its
    level is reported as the removal level (a 10-year band of dates that all lie in one decade, say).
    """
    arrays, normal = [], {}
    for name, values in columns.items():
        kind, level = kinds[name], levels[name]
        if level < removed_level(kind):
            codes = _encode(kind, level, values)
            if codes.size and int(codes.max()) > 0:
                arrays.append(codes)
                normal[name] = level
                continue
        normal[name] = removed_level(kind)
    return arrays, normal


def _evaluate(code_arrays, n, k, removed):
    if not code_arrays:                         # every column removed: all rows are one class, which must itself reach k
        kept = n if n >= k else 0
        return Evaluation(n, kept, n - kept, kept, 1 if kept else 0, removed), np.full(n, kept > 0, dtype=bool)
    key = np.zeros(n, dtype=np.int64)
    for codes in code_arrays:
        key = key * (int(codes.max()) + 1) + codes
    _, inverse, counts = np.unique(key, return_inverse=True, return_counts=True)
    keep = counts[inverse] >= k
    kept = int(keep.sum())
    k_now = int(counts[counts >= k].min()) if kept else 0
    return Evaluation(n, kept, n - kept, k_now, int((counts >= k).sum()), removed), keep


def evaluate(columns, kinds, levels, k) -> tuple:
    """``(Evaluation, keep_mask)`` for one choice of levels. ``columns`` maps name -> list of values."""
    n = len(next(iter(columns.values()))) if columns else 0
    arrays, _ = _arrays(columns, kinds, levels)
    return _evaluate(arrays, n, k, len(columns) - len(arrays))


@dataclass(frozen=True)
class Suggestion:
    levels: dict
    evaluation: Evaluation
    keep_all: dict | None = None            # the best plan that removes no column, whatever it suppresses (within the cap)
    keep_all_evaluation: Evaluation | None = None
    tried: int = 0


def suggest(columns, kinds, k, max_suppress=0.10, keep_all_cap=0.35) -> Suggestion | None:
    """The preferred plan within ``max_suppress`` (a fraction of the rows), or None when there is none.

    ``keep_all`` is the best plan that removes no column and suppresses at most ``keep_all_cap`` of the rows: the honest
    "what would it cost to keep every column" alternative shown next to the suggestion.
    """
    names = list(columns)
    if not names or len(names) > MAX_COLUMNS:
        raise ValueError(f"choose between 1 and {MAX_COLUMNS} quasi-identifiers")
    n = len(columns[names[0]])
    if n == 0 or n > MAX_ROWS:
        raise ValueError(f"a table of 1 to {MAX_ROWS:,} rows")
    per_level = {}
    for name in names:
        kind = kinds[name]
        for level in range(removed_level(kind)):
            codes = _encode(kind, level, columns[name])
            per_level[(name, level)] = codes if int(codes.max()) > 0 else None     # None: constant, i.e. removed in effect
    best = best_all = None
    tried = 0
    for combo in _product([range(LEVELS_FOR[kinds[nm]]) for nm in names]):
        tried += 1
        proposed = dict(zip(names, combo))
        arrays, levels = [], {}
        for nm, lv in proposed.items():
            codes = per_level.get((nm, lv))
            if codes is None:
                levels[nm] = removed_level(kinds[nm])
            else:
                levels[nm] = lv
                arrays.append(codes)
        removed = len(names) - len(arrays)
        ev, _ = _evaluate(arrays, n, k, removed)
        if ev.kept == 0:
            continue
        loss = cell_loss(kinds, levels, ev)
        rank = (removed, round(loss, 6), ev.suppressed)
        if ev.suppressed <= max_suppress * n and (best is None or rank < best[0]):
            best = (rank, levels, ev)
        if removed == 0 and ev.suppressed <= keep_all_cap * n and (best_all is None or rank[1:] < best_all[0][1:]):
            best_all = (rank, levels, ev)
    if best is None:
        return None
    return Suggestion(best[1], best[2], best_all[1] if best_all else None, best_all[2] if best_all else None, tried)


def cell_loss(kinds, levels, ev) -> float:
    """Average information loss per cell (0 nothing lost, 1 everything): each kept row loses its columns' level
    fractions, each suppressed row loses everything (the loss metric of Iyengar 2002, KDD, simplified to level fractions)."""
    columns = len(levels)
    per_kept = sum(level_loss(kinds[nm], lv) for nm, lv in levels.items()) / columns if columns else 0.0
    return (ev.kept * per_kept + ev.suppressed) / ev.rows if ev.rows else 0.0


def _product(ranges):
    combos = [()]
    for r in ranges:
        combos = [c + (x,) for c in combos for x in r]
    return combos


def apply_levels(columns, kinds, levels, k):
    """``(generalised, keep_mask, Evaluation, normalised_levels)``.

    ``generalised`` holds, for every column that still tells rows apart, the generalised text of every row; rows outside
    ``keep_mask`` are the suppressed ones (the caller drops them). Removed columns are not in the result.
    """
    arrays, normal = _arrays(columns, kinds, levels)
    n = len(next(iter(columns.values()))) if columns else 0
    ev, keep = _evaluate(arrays, n, k, len(columns) - len(arrays))
    out = {name: [transform(kinds[name], normal[name], v) for v in vals]
           for name, vals in columns.items() if normal[name] < removed_level(kinds[name])}
    return out, keep, ev, normal
