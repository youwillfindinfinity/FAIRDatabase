"""Standardise a table: map columns to concepts, convert units, check values, build the report and
the data dictionary. Pure functions on lists of strings: no database, no Flask.

``analyse`` reads everything once and groups the problems it finds; ``apply`` takes the user's
decision for each group (set missing, drop the row, keep) and returns the new table. The input is
never modified.
"""
from __future__ import annotations

import datetime
import statistics
from collections import Counter
from dataclasses import dataclass, field

from . import concepts as concept_dictionary
from .units import CONVERTIBLE, UnitError, canonical_unit, convert
from .values import format_number, normalise_sex, parse_date, parse_number

__all__ = ["CUSTOM", "ACTIONS", "Mapping", "MappingError", "UnitNeeded", "UndecidedIssues", "Group", "ColInfo",
           "Analysis", "Outcome", "validate_mappings", "analyse", "apply"]

CUSTOM = "custom"                       # a term the user picked from the ontology search
ACTIONS = ("missing", "drop", "keep")
EXAMPLES = 3


class MappingError(ValueError):
    """The mapping cannot be used; the message is plain and safe to show."""


class UnitNeeded(ValueError):
    def __init__(self, columns):
        self.columns = list(columns)
        super().__init__("Choose a unit for: " + ", ".join(self.columns))


class UndecidedIssues(ValueError):
    def __init__(self, groups):
        self.groups = list(groups)
        super().__init__("Decide what to do with every problem first.")


@dataclass(frozen=True)
class Mapping:
    column: str
    concept: str                        # a dictionary key, or CUSTOM
    unit: str | None = None             # UCUM code of this column's values, from its header or the user
    code: str | None = None             # CUSTOM only: the identifier the user picked (for example CHEBI:15377)
    label: str | None = None            # CUSTOM only
    source: str = "dictionary"          # dictionary | user | ols ("ols" only when the OLS4 exact check matched)
    verified: bool = False              # CUSTOM only: True when the code and label matched in OLS4


@dataclass
class Group:
    column: str
    kind: str
    count: int = 0
    rows: set = field(default_factory=set)
    examples: list = field(default_factory=list)
    action: str | None = None

    @property
    def key(self):
        return f"{self.column}:{self.kind}"


@dataclass
class ColInfo:
    column: str
    new_name: str | None                # None when the column is removed
    concept: str | None
    action: str                         # renamed | kept | removed
    target_unit: str | None = None
    source_units: Counter = field(default_factory=Counter)
    converted: int = 0                  # values whose unit was not the target unit
    rescaled: int = 0                   # of those, values whose number changed
    missing: int = 0
    day_first: int = 0
    recoded: int = 0                    # sex values written as another code
    reformatted: int = 0                # dates written in another form
    unit_missing: bool = False
    before: tuple | None = None         # (min, median, max) of the numbers as written
    after: tuple | None = None


@dataclass
class Analysis:
    header: list
    cells: list                         # cells[j][i]: the converted text of column j, row i (before decisions)
    columns: list
    groups: dict
    cell_groups: dict                   # (i, j) -> group key
    n_rows: int


@dataclass
class Outcome:
    header: list
    rows: list
    kept: list                          # original index of every row that was kept
    report: dict
    dictionary: list
    converted_values: int
    rescaled_values: int
    resolved: int


def _concept_of(m, cs):
    return None if m is None or m.concept == CUSTOM else cs[m.concept]


def _new_name(column, m, cs):
    c = _concept_of(m, cs)
    return c.key if c and c.kind != "unit" else column


def validate_mappings(header, mappings, today=None):
    """Raise MappingError for an unknown column or concept, a concept used twice, or names that would clash."""
    cs = concept_dictionary.concepts(today)
    seen_concepts, new_names = set(), []
    for m in mappings:
        if m.column not in header:
            raise MappingError(f"Column {m.column!r} is not in this dataset.")
        if m.concept == CUSTOM:
            if not (m.code and m.label):
                raise MappingError(f"Column {m.column!r} has a searched term without an identifier.")
        elif m.concept not in cs:
            raise MappingError(f"Unknown standard term {m.concept!r} for column {m.column!r}.")
        elif m.concept in seen_concepts:
            raise MappingError(f"{cs[m.concept].display} is mapped to two columns; a concept can be used once.")
        else:
            seen_concepts.add(m.concept)
    by_col = {m.column: m for m in mappings}
    for column in header:
        m = by_col.get(column)
        c = _concept_of(m, cs)
        if c is not None and c.kind == "unit":
            continue
        new_names.append(_new_name(column, m, cs))
    clashes = [n for n, k in Counter(new_names).items() if k > 1]
    if clashes:
        raise MappingError(f"Two columns would end up with the name {clashes[0]!r}; rename or unmap one.")


def _stats(values):
    return (min(values), statistics.median(values), max(values)) if values else None


def _note(groups, cell_groups, column, kind, i, j, raw):
    g = groups.setdefault((column, kind), Group(column, kind))
    g.count += 1
    g.rows.add(i)
    if len(g.examples) < EXAMPLES and raw not in g.examples:
        g.examples.append(raw)
    cell_groups[(i, j)] = g.key


def analyse(header, rows, mappings, today=None) -> Analysis:
    """Convert and check every value once. Nothing is dropped or blanked yet: the user decides that."""
    today = today or datetime.date.today()
    validate_mappings(header, mappings, today)
    cs = concept_dictionary.concepts(today)
    by_col = {m.column: m for m in mappings}
    index = {c: j for j, c in enumerate(header)}
    unit_col = next((m.column for m in mappings if m.concept != CUSTOM and cs[m.concept].kind == "unit"), None)
    groups, cell_groups, cells, infos = {}, {}, [], []
    for j, column in enumerate(header):
        m = by_col.get(column)
        c = _concept_of(m, cs)
        raw = [r[j] if r[j] is not None else "" for r in rows]
        info = ColInfo(column, _new_name(column, m, cs), m.concept if m else None,
                       "removed" if c and c.kind == "unit" else "renamed" if c else "kept")
        if info.action == "removed":
            info.new_name = None
            cells.append([])
        elif c is not None and c.value == "number":
            cells.append(_number_column(rows, raw, j, m, c, info, groups, cell_groups, unit_col, index))
        elif c is not None and c.value == "sex_code":
            cells.append(_sex_column(raw, j, c, info, groups, cell_groups))
        elif c is not None and c.value == "iso_date":
            cells.append(_date_column(raw, j, c, info, groups, cell_groups, today))
        else:
            info.missing = sum(1 for v in raw if not v.strip())
            cells.append(list(raw))
        infos.append(info)
    return Analysis(list(header), cells, infos, groups, cell_groups, len(rows))


def _number_column(rows, raw, j, m, c, info, groups, cell_groups, unit_col, index):
    target = c.unit if c.unit in CONVERTIBLE else None
    info.target_unit = c.unit
    unit_cells = [r[index[unit_col]] for r in rows] if (target and unit_col) else None
    fixed = m.unit if (target and not unit_col) else None
    info.unit_missing = bool(target and not unit_col and fixed is None)
    out, before, after = [], [], []
    for i, text in enumerate(raw):
        t = text.strip()
        if not t:
            info.missing += 1
            out.append("")
            continue
        try:
            x = parse_number(t)
        except ValueError:
            _note(groups, cell_groups, info.column, "not_a_number", i, j, t)
            out.append(t)
            continue
        before.append(x)
        original = x
        if target and not info.unit_missing:
            source = canonical_unit(unit_cells[i]) if unit_cells is not None else fixed
            if unit_cells is not None:
                info.source_units[source or (unit_cells[i].strip() or "(blank)")] += 1
            else:
                info.source_units[source] += 1
            try:
                if source is None or source not in CONVERTIBLE:
                    raise UnitError("unit")
                y = convert(x, source, target, c.key)
            except UnitError:
                _note(groups, cell_groups, info.column, "unknown_unit", i, j,
                      unit_cells[i].strip() if unit_cells is not None else str(fixed))
                out.append(t)
                continue
            if source != target:
                info.converted += 1
                info.rescaled += abs(y - x) > 1e-12 * max(1.0, abs(x))
            x = y
        after.append(x)
        keep_text = x == original          # nothing changed the number: keep the text as it was written
        issue = None
        if c.min is not None and x < c.min:
            issue = "negative" if c.min == 0 and x < 0 else "below_range"
        elif c.max is not None and x > c.max:
            issue = "above_range"
        if issue:
            _note(groups, cell_groups, info.column, issue, i, j, format_number(x))
        out.append(t if keep_text and "," not in t else format_number(x))
    info.before, info.after = _stats(before), _stats(after)
    return out


def _sex_column(raw, j, c, info, groups, cell_groups):
    out = []
    for i, text in enumerate(raw):
        if not text.strip():
            info.missing += 1
            out.append("")
            continue
        code = normalise_sex(text)
        if code is None:
            _note(groups, cell_groups, info.column, "unknown_code", i, j, text.strip())
            out.append(text.strip())
        else:
            info.recoded += code != text.strip()
            out.append(code)
    return out


def _date_column(raw, j, c, info, groups, cell_groups, today):
    out = []
    for i, text in enumerate(raw):
        if not text.strip():
            info.missing += 1
            out.append("")
            continue
        try:
            d, assumed = parse_date(text)
        except ValueError:
            _note(groups, cell_groups, info.column, "bad_date", i, j, text.strip())
            out.append(text.strip())
            continue
        info.day_first += assumed
        info.reformatted += d.isoformat() != text.strip()
        if (c.min is not None and d < c.min) or (c.max is not None and d > c.max):
            _note(groups, cell_groups, info.column, "date_out_of_range", i, j, d.isoformat())
        out.append(d.isoformat())
    return out


def _dictionary_entry(info, m, cs, raw_column_values):
    c = _concept_of(m, cs)
    entry = {"column": info.new_name, "source_column": info.column, "concept": None, "label": None,
             "system": None, "code": None, "code_label": None, "type": "text", "unit_ucum": None,
             "role": "other", "specimen": None, "code_set": None, "verified": None}
    if m is not None and m.concept == CUSTOM:
        entry.update(concept=CUSTOM, label=m.label, code=m.code, code_label=m.label, verified=bool(m.verified),
                     system=m.code.split(":", 1)[0] if ":" in m.code else None)
    elif c is not None:
        role = {"analyte": "measurement", "measure": "measurement", "taxon": "measurement",
                "demographic": "category", "date": "date", "identifier": "identifier"}.get(c.kind, "other")
        entry.update(concept=c.key, label=c.display, system=c.system, code=c.code, code_label=c.code_label,
                     type={"number": "number", "sex_code": "code", "iso_date": "date", "id": "identifier"}
                     .get(c.value, "identifier" if c.kind == "identifier" else "text"),
                     unit_ucum=c.unit, role=role)
        if c.specimen:
            sp = cs[c.specimen]
            entry["specimen"] = {"concept": sp.key, "label": sp.display, "system": sp.system, "code": sp.code}
        if c.value == "sex_code":
            entry["code_set"] = ["male", "female", "unknown"]
    else:
        values = [v for v in raw_column_values if v.strip()]
        try:
            for v in values:
                parse_number(v)
            if values:
                entry["type"] = "number"
        except ValueError:
            pass
    return entry


def apply(analysis: Analysis, mappings, decisions, patient_column=None, today=None) -> Outcome:
    """The new table. ``decisions`` maps ``"column:kind"`` to missing, drop or keep, for every group."""
    today = today or datetime.date.today()
    cs = concept_dictionary.concepts(today)
    by_col = {m.column: m for m in mappings}
    short = [i.column for i in analysis.columns if i.unit_missing]
    if short:
        raise UnitNeeded(short)
    undecided = [g for g in analysis.groups.values() if decisions.get(g.key) not in ACTIONS]
    if undecided:
        raise UndecidedIssues(undecided)
    for g in analysis.groups.values():
        g.action = decisions[g.key]
    dropped = set()
    blank = set()
    for g in analysis.groups.values():
        if g.action == "drop":
            dropped |= g.rows
        elif g.action == "missing":
            blank |= {(i, j) for (i, j), k in analysis.cell_groups.items() if k == g.key}
    kept = [i for i in range(analysis.n_rows) if i not in dropped]
    out_cols = [(j, info) for j, info in enumerate(analysis.columns) if info.action != "removed"]
    rows = [[None if (i, j) in blank else analysis.cells[j][i] for j, _ in out_cols] for i in kept]   # NULL, not an empty string
    header = [info.new_name for _, info in out_cols]
    dictionary = [_dictionary_entry(info, by_col.get(info.column), cs, analysis.cells[j])
                  for j, info in out_cols]
    if patient_column:
        pid = cs["patient_id"]
        dictionary.insert(0, {"column": patient_column, "source_column": patient_column, "concept": pid.key,
                              "label": pid.display, "system": None, "code": None, "code_label": None,
                              "type": "identifier", "unit_ucum": None, "role": "identifier", "specimen": None,
                              "code_set": None, "verified": None, "note": "kept as the stored (already hashed) key"})
    resolved = sum(g.count for g in analysis.groups.values())
    report = {
        "rows_in": analysis.n_rows, "rows_out": len(kept), "rows_dropped": len(dropped),
        "converted_values": sum(i.converted for i in analysis.columns),
        "rescaled_values": sum(i.rescaled for i in analysis.columns),
        "values_set_missing": len(blank), "issues_resolved": resolved,
        "sex_recoded": sum(i.recoded for i in analysis.columns),
        "dates_reformatted": sum(i.reformatted for i in analysis.columns),
        "columns": [{
            "column": i.column, "new_name": i.new_name, "action": i.action, "concept": i.concept,
            "target_unit": i.target_unit, "source_units": {str(k): v for k, v in i.source_units.items()},
            "converted": i.converted, "rescaled": i.rescaled, "missing": i.missing,
            "dates_read_day_first": i.day_first, "sex_recoded": i.recoded, "dates_reformatted": i.reformatted,
            "before": i.before, "after": i.after,
        } for i in analysis.columns],
        "issues": [{"column": g.column, "kind": g.kind, "count": g.count, "action": g.action}
                   for g in analysis.groups.values()],
        "assumptions": _assumptions(analysis),
    }
    return Outcome(header, rows, kept, report, dictionary, report["converted_values"],
                   report["rescaled_values"], resolved)


def _assumptions(analysis):
    notes = ["Numbers are written with at most 6 significant digits.",
             "Plausible ranges are those of the built-in dictionary, not clinical limits."]
    if any(i.concept == "hba1c" for i in analysis.columns):
        notes.append("HbA1c values are taken to be in % (mmol/mol is not converted).")
    day_first = sum(i.day_first for i in analysis.columns)
    if day_first:
        notes.append(f"{day_first} dates such as 03-04-2024 were read day first (3 April), "
                     "because both parts could be a month.")
    return notes
