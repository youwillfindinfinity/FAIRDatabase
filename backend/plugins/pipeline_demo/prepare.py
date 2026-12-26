"""Bring a new track session's data to where the track starts (design section 4.4)."""
from __future__ import annotations

import logging

from kernel import standardise as ks

from . import loading, recorder

__all__ = ["prepare", "PREPARE_FAILED", "BUDGET_SPENT"]

PREPARE_FAILED = ("The data for this track could not be fully prepared. What was loaded is kept; you can finish the "
                  "steps yourself from the board.")
BUDGET_SPENT = ("Your earlier data has too little privacy budget left for another training run, so this track starts "
                "with fresh data.")
CONTINUED = "Your datasets from an earlier session are ready to use."
LOADED = "We loaded the three hospitals' synthetic files for you."
STANDARDISED = ("We loaded and standardised the data for you: the suggested terms and units, and problem values set "
                "to missing.")

_log = logging.getLogger(__name__)


def _standardise(db, session_id, owner_id):
    done = loading.standardised_versions(db, session_id)
    for d in loading.session_datasets(db, session_id):
        if d["role"] not in ("main", "party") or d["dataset_id"] in done:
            continue
        mark = recorder.event_mark()
        try:
            with db.cursor() as cur:
                ks.standardise_defaults(cur, owner_id, d["dataset_id"])
            db.commit()
        except Exception:
            recorder.discard_events(since=mark)     # this site's work is rolled back: it did not happen
            raise


def prepare(db, session_id, owner_id, story, keep) -> list:
    """``[(flash category, message)]`` for a session just started. ``keep``: continue with the user's earlier datasets
    of this world when they are in the needed state, else prepare fresh copies. Never raises."""
    if story.starts_from == "none":
        return []
    notes = []
    try:
        if keep:
            rows = loading.reusable_datasets(db, owner_id, story).get(story.starts_from)
            if rows and loading.spends_budget(story) and loading.budget_spent(db, owner_id, rows):
                notes.append(("info", BUDGET_SPENT))
            elif rows:
                loading.link_datasets(db, session_id, owner_id, rows)
                return [("info", CONTINUED)]
        with recorder.preparing():
            loading.load_sites(db, session_id, owner_id, story, ("main", "party"))
            if story.starts_from == "standardised":
                _standardise(db, session_id, owner_id)
                return notes + [("info", STANDARDISED)]
        return notes + [("info", LOADED)]
    except loading.TooManyCopies as exc:
        recorder._safe_rollback(db)
        return notes + [("warning", str(exc))]
    except Exception:  # noqa: BLE001 — a plain sentence; the detail (it may hold server paths) goes to the log
        recorder._safe_rollback(db)
        _log.exception("preparing the data of a demo session failed")
        return notes + [("warning", PREPARE_FAILED)]
