"""Suggest a concept for a column name. Offline: exact aliases first, then a unit written at the end
of the header ('pfoangml' is 'pfoa' in ng/mL), then a close spelling. Never looks at values."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from . import concepts
from .units import CONVERTIBLE, split_unit_suffix

__all__ = ["Suggestion", "header_key", "suggest_column", "suggest_columns", "unit_for"]

SIMILAR = 0.85
MIN_SIMILAR_LENGTH = 5


@dataclass(frozen=True)
class Suggestion:
    concept: str
    how: str                    # alias | unit-in-header | similar
    unit: str | None = None     # UCUM code read from the header


def header_key(name) -> str:
    """Lower case letters and digits only: 'PFOA nmol/L' and 'pfoa_nmol_l' both become 'pfoanmoll'."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def suggest_column(name):
    key = header_key(name)
    if not key:
        return None
    exact = concepts.by_alias(key)
    stem, unit = split_unit_suffix(key)
    if exact:
        return Suggestion(exact, "alias")
    if unit and (found := concepts.by_alias(stem)):
        return Suggestion(found, "unit-in-header", unit)
    if len(stem) >= MIN_SIMILAR_LENGTH:
        pool = {a: c.key for c in concepts.concepts().values() for a in c.aliases if len(a) >= MIN_SIMILAR_LENGTH}
        close = difflib.get_close_matches(stem, list(pool), n=1, cutoff=SIMILAR)
        if close:
            return Suggestion(pool[close[0]], "similar", unit)
    return None


def suggest_columns(names) -> dict:
    """{column: Suggestion} for the columns that got one. A concept is suggested for at most one
    column (the first), because a standardised dataset holds each concept once."""
    out, used = {}, set()
    for name in names:
        s = suggest_column(name)
        if s and s.concept not in used:
            used.add(s.concept)
            out[name] = s
    return out


def unit_for(column, key, previous=None):
    """The unit the pages give a mapped column: the one saved for the same term, else the one its name ends in. None
    for a term without a convertible unit."""
    c = concepts.get(key)
    if c is None or c.unit not in CONVERTIBLE:
        return None
    if previous is not None and previous.concept == key and previous.unit:
        return previous.unit
    return split_unit_suffix(header_key(column))[1]
