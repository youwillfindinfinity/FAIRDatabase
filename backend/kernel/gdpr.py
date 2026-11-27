"""GDPR helpers for plugins. See ``backend/src/privacy/gdpr_store.py``.

``latest_protections(cur, owner_id, dataset_ids)`` gives the latest protected copy of each dataset; ``assert_erased(cur,
dataset_ids)`` raises ``EraseIncomplete`` when GDPR rows of datasets that were just deleted are still there (a deletion
must then stop and roll back instead of leaving them behind).
"""
from src.privacy.gdpr_store import EraseIncomplete, assert_erased, latest_protections

__all__ = ["EraseIncomplete", "assert_erased", "latest_protections"]
