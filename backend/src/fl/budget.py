"""The privacy budget of a federated run: every site's chain of dataset versions is charged for every round.

A site's data is used in every round, so each round costs EVERY site's budget that site's own epsilon of the round (the sites hold
different people, so the charges run in parallel and are not added together; a site with more patients pays less). A site's budget is the chain of its dataset versions (the
original, its standardised copy, its protected copies: ``gdpr_store.lineage_budgets``), charged atomically
(``gdpr_store.charge_budgets``, ``spent + amount <= total + 1e-9``). A chain with NO enrolled budget is NOT allowed for a
dataset-bound run: the legacy rule "no row means allowed" (``kernel.dp_budget.consume_epsilon_guarded``) stays only for tasks
that are not bound to a dataset. Counts, ids and epsilons only.
"""
from __future__ import annotations

from src.privacy import gdpr_store

__all__ = ["NO_BUDGET", "problems", "charge_round", "remaining"]

NO_BUDGET = ("No privacy budget is set for this data. Federated learning spends privacy budget, so each site's dataset has "
             "to be enrolled with a total first.")


DEFAULT_RUN_EPSILON = 10.0          # what one training run spends unless the user chooses less
MIN_RUN_EPSILON = 1.0               # the smallest epsilon a run may be given

def _each(amount, n):
    return list(amount) if isinstance(amount, (list, tuple)) else [float(amount)] * n


def problems(cur, dataset_ids, owner_id, epsilon_needed):
    """Plain sentences for everything that stops a run before it starts (empty list: it may start). ``epsilon_needed`` is the
    epsilon of the whole run (one number, or one per site); every budget in every site's chain must hold at least that much."""
    out, seen = [], {}
    needed = _each(epsilon_needed, len(dataset_ids))
    for i, ds in enumerate(dataset_ids, 1):
        chain = gdpr_store.lineage_budgets(cur, ds, owner_id)
        if not chain:
            out.append(f"Site {i}: " + NO_BUDGET)
            continue
        for b in chain:
            if b["dataset_id"] in seen:
                out.append(f"Site {i} and site {seen[b['dataset_id']]} are versions of the same data: choose one dataset per site.")
            seen.setdefault(b["dataset_id"], i)
            if b["remaining"] + 1e-9 < needed[i - 1]:
                out.append(f"Site {i}: the privacy budget has {b['remaining']:.3g} left and the run needs {needed[i - 1]:.3g}.")
    return list(dict.fromkeys(out))


def remaining(cur, dataset_ids, owner_id):
    """The smallest remaining budget over every site's chain (None when a chain has no budget)."""
    left = []
    for ds in dataset_ids:
        chain = gdpr_store.lineage_budgets(cur, ds, owner_id)
        if not chain:
            return None
        left.append(min(b["remaining"] for b in chain))
    return min(left) if left else None


def charge_round(cur, dataset_ids, owner_id, amount):
    """Charge every site's chain its own amount (``amount``: one number for all, or one per site). True when all fit; False when any
    chain refuses or has no budget (the caller must roll back, which undoes the charges already made on earlier sites)."""
    for ds, a in zip(dataset_ids, _each(amount, len(dataset_ids))):
        if not gdpr_store.charge_budgets(cur, ds, owner_id, a):      # None: does not fit; []: nothing enrolled = not allowed
            return False
    return True
