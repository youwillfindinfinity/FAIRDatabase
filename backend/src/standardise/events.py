"""The behind-the-scenes events of standardisation, shared by the pages and by ``auto``. ``prepared=True`` marks work the
platform did on the user's behalf (the demo's prepared tracks)."""
from __future__ import annotations

from kernel import trace

from .pipeline import CUSTOM


def _emit(event, plain, technical, prepared):
    if prepared:
        technical = dict(technical, prepared=True)
    trace.emit(event, plain=plain, technical=technical, pillar="standardisation")


def mapping_saved(dataset_id, mapped, total, prepared=False):
    who = "Mapped" if prepared else "You mapped"
    _emit("standardise.mapping_saved", f"{who} {mapped} of {total} columns to standard terms.",
          {"dataset_id": dataset_id, "mapped_columns": mapped, "unmapped_columns": total - mapped}, prepared)


def units_harmonised(dataset_id, columns, converted, prepared=False):
    who = "Set" if prepared else "You set"
    _emit("standardise.units_harmonised",
          f"{who} the units of {columns} concentration columns; {converted} values will be converted to one unit.",
          {"dataset_id": dataset_id, "converted_values": converted, "concepts": columns}, prepared)


def value_issues_resolved(dataset_id, issues, resolved, prepared=False):
    who = "Problem values were set to missing" if prepared else "You decided what to do with problem values"
    _emit("standardise.value_issues_resolved", f"{who}: {issues} kinds ({resolved} values).",
          {"dataset_id": dataset_id, "issues": issues, "resolved": resolved}, prepared)


def dataset_created(dataset_id, source_dataset_id, outcome, prepared=False):
    _emit("standardise.dataset_created",
          f"Created a standardised copy: {len(outcome.rows)} rows and {len(outcome.header)} columns. "
          "The original is unchanged.",
          {"dataset_id": dataset_id, "source_dataset_id": source_dataset_id, "rows": len(outcome.rows),
           "columns": len(outcome.header),
           "concepts": sorted(d["concept"] for d in outcome.dictionary if d["concept"] and d["concept"] != CUSTOM)},
          prepared)
