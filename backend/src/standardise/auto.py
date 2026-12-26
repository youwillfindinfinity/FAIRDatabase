"""Standardise a dataset with the default choices, without the pages (the demo's prepared tracks).

The same pipeline and store calls as the pages: every column with a dictionary suggestion is mapped to it, with the unit
its name ends in; every problem value is set to missing (the pages pre-select nothing, so this is the default chosen
here: it keeps every row and invents no value); then the standardised copy is created. The caller owns the transaction.
"""
from __future__ import annotations

from . import events, headers, pipeline, store
from .pipeline import CUSTOM, Mapping
from .units import CONVERTIBLE
from . import concepts as concept_dictionary

__all__ = ["standardise_defaults"]

DECISION = "missing"


def standardise_defaults(cur, user_id, dataset_id) -> int:
    """The id of the new standardised copy of the user's dataset. Raises ``store.DatasetProblem`` (and the pipeline's
    own errors) when the defaults cannot standardise it; the source is never changed."""
    if not store.tables_ready(cur):
        raise store.DatasetProblem("Standardisation is not set up on this database yet; ask an admin.")
    source = store.own_dataset(cur, dataset_id, user_id)
    if source is None or store.version_row(cur, source["id"]):
        raise store.DatasetProblem("There is no original dataset of yours with this id.")
    store.lock_dataset(cur, source["id"])
    patient_col, header, patients, data = store.read_dataset(cur, source, user_id)
    suggestions = headers.suggest_columns(header)
    mappings = [Mapping(c, suggestions[c].concept, headers.unit_for(c, suggestions[c].concept))
                for c in header if c in suggestions]
    if not mappings:
        raise store.DatasetProblem("No column of this dataset has a suggested standard term.")
    pipeline.validate_mappings(header, mappings)
    store.save_mappings(cur, source["id"], user_id, mappings)
    events.mapping_saved(source["id"], len(mappings), len(header), prepared=True)

    analysis = pipeline.analyse(header, data, mappings)
    short = [i.column for i in analysis.columns if i.unit_missing]
    if short:
        raise pipeline.UnitNeeded(short)
    has_unit_column = any(m.concept != CUSTOM and concept_dictionary.get(m.concept).kind == "unit" for m in mappings)
    if not has_unit_column:
        store.save_units(cur, source["id"], user_id, {m.column: m.unit for m in mappings if m.unit in CONVERTIBLE})
    columns = sum(i.target_unit in CONVERTIBLE and i.action != "removed" for i in analysis.columns)
    events.units_harmonised(source["id"], columns, sum(i.converted for i in analysis.columns), prepared=True)

    decisions = {g.key: DECISION for g in analysis.groups.values()}
    decisions.update({g.key: DECISION for g in pipeline.resolve(analysis, decisions).groups.values()})
    questions = pipeline.page_groups(analysis, decisions)
    outcome = pipeline.apply(analysis, mappings, decisions, patient_column=patient_col)
    if not outcome.rows:
        raise store.DatasetProblem("The default choices would leave no rows.")
    made = store.create_version(cur, owner_id=user_id, source=source, patient_col=patient_col, patients=patients,
                                outcome=outcome)
    if questions:
        events.value_issues_resolved(source["id"], len(questions), outcome.resolved, prepared=True)
    events.dataset_created(made.dataset_id, source["id"], outcome, prepared=True)
    return made.dataset_id
