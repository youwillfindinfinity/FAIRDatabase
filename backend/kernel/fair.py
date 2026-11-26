"""FAIR helpers for plugins. See ``backend/src/fair/``.

``latest_scores(cur, owner_id, dataset_ids)`` gives the last recorded FAIR score per dataset; ``assert_erased(cur,
dataset_ids)`` raises ``EraseIncomplete`` when FAIR rows of datasets that were just deleted are still there (a
deletion must then stop and roll back instead of leaving them behind).
"""
from src.fair.store import EraseIncomplete, assert_erased, latest_scores

__all__ = ["EraseIncomplete", "assert_erased", "latest_scores"]
