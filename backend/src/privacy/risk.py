"""Re-identification risk of a table: equivalence classes, k and the people who stand out. Pure: no database, no Flask.

An *equivalence class* is the set of rows that share one combination of quasi-identifier values. A table is
**k-anonymous** when every class has at least k rows (Sweeney 2002, "k-anonymity: a model for protecting privacy",
International Journal of Uncertainty, Fuzziness and Knowledge-Based Systems 10(5):557-570). ``k`` below is the size of the smallest class.
A missing value (None or an empty string) is a value of its own: a row with a missing quasi-identifier is still a
person. (AnonyBiome used to leave such rows out of every class; see tests/privacy/test_anonybiome_fixes.py.)

The P(29) score is the platform's existing combination of k-anonymity, an entropy-based l-diversity variant and
t-closeness (``AnonyBiome.anonymization.p_29``); ``p29`` here calls it and says when it cannot.
Machanavajjhala et al. 2007 (l-diversity, ACM TKDD 1(1)) and Li, Li and Venkatasubramanian 2007 (t-closeness, ICDE) are
the references to read for those two; the entropy used by the platform is normalised by the number of distinct values of
the sensitive attribute, which is a variant of entropy l-diversity, not the definition itself, and a continuous
sensitive attribute (every value distinct) makes the entropy a function of the class size only.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

__all__ = ["Risk", "DEFAULT_K", "MAX_P29_CLASSES", "class_key", "class_sizes", "assess", "p29", "dots", "people_view"]

DEFAULT_K = 5
MAX_P29_CLASSES = 1_500       # above this many equivalence classes P(29) is not computed: it loops over the classes


def _cell(value) -> str:
    return "" if value is None else str(value).strip()      # whitespace only is missing, like generalise.transform


def class_key(row, indexes) -> tuple:
    return tuple(_cell(row[i]) for i in indexes)


def class_sizes(rows, indexes) -> Counter:
    """Size of every equivalence class, keyed by the class's quasi-identifier values."""
    return Counter(class_key(r, indexes) for r in rows)


@dataclass(frozen=True)
class Risk:
    rows: int
    classes: int
    k: int                  # size of the smallest class (0 for an empty table)
    unique: int             # rows that are alone in their class
    at_risk: int            # rows in a class smaller than ``k_target``
    k_target: int
    histogram: tuple        # ((size, rows in classes of that size), ...) sorted by size

    @property
    def reached(self) -> bool:
        return self.rows > 0 and self.k >= self.k_target

    @property
    def at_risk_share(self) -> float:
        return self.at_risk / self.rows if self.rows else 0.0


def assess(rows, indexes, k_target=DEFAULT_K) -> Risk:
    """Risk of ``rows`` (sequences of cells) for the quasi-identifiers at ``indexes``."""
    if not indexes:
        raise ValueError("choose at least one quasi-identifier")
    sizes = class_sizes(rows, indexes)
    people_by_size = Counter()
    for size in sizes.values():
        people_by_size[size] += size
    n = sum(sizes.values())
    return Risk(rows=n, classes=len(sizes), k=min(sizes.values()) if sizes else 0,
                unique=people_by_size.get(1, 0), at_risk=sum(p for s, p in people_by_size.items() if s < k_target),
                k_target=k_target, histogram=tuple(sorted(people_by_size.items())))


def dots(total, at_risk, suppressed=0, limit=400) -> dict:
    """Counts for diagram 2 (one dot per ``per`` people, at most about ``limit`` dots): ``red`` dots for people whose group
    is below k, ``blue`` for people in a group of k or more, ``gone`` for rows that were removed. Numbers only."""
    if total <= 0:
        return {"per": 1, "red": 0, "blue": 0, "gone": 0}
    per = max(1, -(-total // limit))
    red = -(-at_risk // per) if at_risk else 0
    gone = -(-suppressed // per) if suppressed else 0
    return {"per": per, "red": red, "blue": max(0, -(-total // per) - red - gone), "gone": gone}


def people_view(risk: Risk, suppressed=0, limit=400) -> dict:
    """Everything diagram 2 shows, as plain numbers: the risk, how many rows were removed, and the dot counts."""
    return {"rows": risk.rows, "total": risk.rows + suppressed, "classes": risk.classes, "k": risk.k, "unique": risk.unique,
            "at_risk": risk.at_risk, "k_target": risk.k_target, "suppressed": suppressed, "histogram": risk.histogram,
            **dots(risk.rows + suppressed, risk.at_risk, suppressed, limit)}


def p29(header, rows, qi_columns, sensitive_columns):
    """The platform's P(29) score (0..1) for these columns, or None when it cannot be computed.

    None means: no sensitive column, an empty table, a sensitive column with a single value or more equivalence classes
    than ``MAX_P29_CLASSES`` (the work grows with the number of classes). The score is 0 whenever some class has one row, because AnonyBiome then reports a violation.
    """
    if not sensitive_columns or not rows:
        return None
    import pandas as pd
    from AnonyBiome.anonymization.p_29 import P_29_score

    pos = {c: i for i, c in enumerate(header)}
    data = {}
    for c in qi_columns:
        data[c] = [_cell(r[pos[c]]) for r in rows]
    for c in sensitive_columns:
        if c in data:
            continue
        raw = [r[pos[c]] for r in rows]
        series = pd.to_numeric(pd.Series([None if v in (None, "") else v for v in raw]), errors="coerce")
        data[c] = series if series.notna().all() else pd.Series([_cell(v) for v in raw])
    frame = pd.DataFrame(data)
    sensitive = [c for c in sensitive_columns if c not in qi_columns]
    if not sensitive or any(frame[c].nunique() <= 1 for c in sensitive):
        return None
    classes = frame.groupby(list(qi_columns), dropna=False).ngroups
    if classes > MAX_P29_CLASSES:
        return None
    try:
        return round(float(P_29_score(frame, list(qi_columns), sensitive).score), 4)
    except Exception:  # noqa: BLE001 — a score that cannot be computed is "not computed", never a crash
        return None
