"""Federated-learning data helpers for plugins. See ``backend/src/fl/``.

``prepare(cur, dataset_ids, owner_id, target)`` reads the owner's datasets (standardised, or protected where one exists), builds
the training contract and returns ``(contract, sites)``; ``encode_site(contract, header, rows)`` turns one site into ``(X, y, info)``.
``lineages(cur, owner_id)`` lists one entry per dataset lineage (the newest protected copy, else the standardised one, else the original);
``list_datasets(cur, owner_id)`` lists the owner's datasets with the id of a standardised copy; ``locate`` finds where one site is read from (no rows), ``resolve`` reads it;
``partition`` splits one dataset into simulated sites (by a column's value or at random); ``build_from_sites`` builds the
contract from sites that are already resolved. ``NotStandardised`` carries the standardisation tip. ``problems`` /
``charge_round`` check and charge the privacy budget of every site's chain of versions for a run (a chain with no enrolled
budget is refused).
"""
from src.fl.budget import DEFAULT_RUN_EPSILON, NO_BUDGET, charge_round, problems, remaining
from src.fl.contract import MIN_TRAIN_PATIENTS, STANDARDISE_TIP, ContractError, drawer_json, encode_site, training_patients
from src.fl.sites import NotStandardised, SiteProblem, build_from_sites, lineages, locate, partition, prepare, resolve, target_choices, target_concepts
from src.standardise.store import list_datasets

__all__ = ["DEFAULT_RUN_EPSILON", "MIN_TRAIN_PATIENTS", "training_patients", "NO_BUDGET", "STANDARDISE_TIP", "ContractError", "NotStandardised", "SiteProblem", "build_from_sites", "charge_round",
           "drawer_json", "encode_site", "lineages", "list_datasets", "locate", "partition", "prepare", "problems", "remaining", "resolve", "target_choices", "target_concepts"]
