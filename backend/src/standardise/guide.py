"""Which of a user's datasets would have numbers changed by a unit conversion if standardised.

Used by the demo board to point the Show me arrow at the right hospital. Reads stored values only to
analyse them; nothing is written, and it needs none of the new tables.
"""
from __future__ import annotations

from . import headers, pipeline, store
from .pipeline import Mapping
from .units import CONVERTIBLE

__all__ = ["rescaling_datasets"]


def rescaling_datasets(cur, user_id, dataset_ids) -> list:
    """The ids, in the order given, whose suggested mapping rescales at least one value (nmol/L to ng/mL)."""
    found = []
    for dataset_id in dataset_ids:
        source = store.own_dataset(cur, dataset_id, user_id)
        if source is None:
            continue
        try:
            _, header, _, rows = store.read_dataset(cur, source, user_id)
            mappings = [Mapping(c, s.concept, s.unit if s.unit in CONVERTIBLE else None)
                        for c, s in headers.suggest_columns(header).items()]
            analysis = pipeline.analyse(header, rows, mappings)
        except (store.DatasetProblem, pipeline.MappingError):
            continue
        if any(info.rescaled for info in analysis.columns):
            found.append(dataset_id)
    return found
