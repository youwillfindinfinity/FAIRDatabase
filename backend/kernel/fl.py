"""Federated-learning data helpers for plugins. See ``backend/src/fl/``.

``prepare(cur, dataset_ids, owner_id, target)`` reads the owner's datasets (standardised, or protected where one exists), builds
the training contract and returns ``(contract, sites)``; ``encode_site(contract, header, rows)`` turns one site into ``(X, y, info)``.
``lineages(cur, owner_id)`` lists one entry per dataset lineage (the newest protected copy, else the standardised one, else the original);
``list_datasets(cur, owner_id)`` lists the owner's datasets with the id of a standardised copy; ``locate`` finds where one site is read from (no rows), ``resolve`` reads it;
``partition`` splits one dataset into simulated sites (by a column's value or at random); ``build_from_sites`` builds the
contract from sites that are already resolved. ``NotStandardised`` carries the standardisation tip. ``problems`` /
``charge_round`` check and charge the privacy budget of every site's chain of versions for a run (a chain with no enrolled
budget is refused).

``register_budget_advice(fn)`` lets a plugin add, to a refusal for a used-up budget, how to get going again:
``fn(cur, owner_id, dataset_ids, smallest_left)`` returns a sentence, or None when the datasets are not its own.
"""
import logging

from src.fl.budget import DEFAULT_RUN_EPSILON, MIN_RUN_EPSILON, NO_BUDGET, charge_round, problems, remaining
from src.fl.contract import MIN_TRAIN_PATIENTS, STANDARDISE_TIP, ContractError, drawer_json, encode_site, training_patients
from src.fl.sites import NotStandardised, SiteProblem, build_from_sites, lineages, locate, partition, prepare, resolve, target_choices, target_concepts
from src.standardise.store import list_datasets

__all__ = ["DEFAULT_RUN_EPSILON", "MIN_RUN_EPSILON", "budget_advice", "register_budget_advice", "MIN_TRAIN_PATIENTS", "training_patients", "NO_BUDGET", "STANDARDISE_TIP", "ContractError", "NotStandardised", "SiteProblem", "build_from_sites", "charge_round",
           "drawer_json", "encode_site", "lineages", "list_datasets", "locate", "partition", "prepare", "problems", "remaining", "resolve", "target_choices", "target_concepts"]

_advisers: list = []


def register_budget_advice(fn) -> None:
    if fn not in _advisers:
        _advisers.append(fn)


def budget_advice(cur, owner_id, dataset_ids, left):
    """The first sentence a registered adviser gives, else None. Never raises: it only adds to a refusal."""
    for fn in list(_advisers):
        try:
            said = fn(cur, owner_id, dataset_ids, left)
        except Exception as exc:  # noqa: BLE001 — the class only
            logging.getLogger(__name__).warning("a budget adviser failed: %s", type(exc).__name__)
            continue
        if said:
            return said
    return None
