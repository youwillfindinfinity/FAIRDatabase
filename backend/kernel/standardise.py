"""Standardisation helpers for plugins. See ``backend/src/standardise/``.

``rescaling_datasets(cur, user_id, dataset_ids)`` lists the user's datasets whose standardisation would
convert units (the demo uses it to point its "Show me" arrow at the right dataset).
"""
from src.standardise.guide import rescaling_datasets

__all__ = ["rescaling_datasets"]
