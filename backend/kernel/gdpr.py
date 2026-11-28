"""GDPR helpers for plugins. See ``backend/src/privacy/gdpr_store.py``.

``latest_protections(cur, owner_id, dataset_ids)`` gives the latest protected copy of each dataset; ``assert_erased(cur,
dataset_ids, owner_id)`` raises ``EraseIncomplete`` when GDPR rows of the owner's datasets that were just deleted are still there (a deletion
must then stop and roll back instead of leaving them behind).

``lineage_budgets(cur, dataset_id, owner_id)`` lists every enrolled privacy budget in the chain of versions a dataset belongs to;
``charge_budgets(cur, dataset_id, owner_id, amount)`` charges ``amount`` of epsilon to ALL of them atomically or to none (None when one
does not fit, an empty list when nothing is enrolled; the caller rolls back and commits). Prefer these to
``kernel.dp_budget.consume_epsilon_guarded``, which is per dataset id, can overshoot and allows spending when no budget row exists.
"""
from src.privacy.gdpr_store import EraseIncomplete, assert_erased, charge_budgets, latest_protections, lineage_budgets

__all__ = ["EraseIncomplete", "assert_erased", "charge_budgets", "latest_protections", "lineage_budgets"]
