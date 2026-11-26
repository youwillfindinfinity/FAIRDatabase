"""The existing dataset search also finds datasets by their FAIR title, subjects and standard concepts (design section 8).

``add_matches`` is called by the dashboard search after its column-name search. It only ever adds datasets the
caller may read: the matching tables go through ``filter_readable_tables`` (owner or grant), and for every role
the demo's hidden-tables registry is asked with fail-closed behaviour. When that lookup fails, or anything else
fails, nothing is added: the search still answers with what it found. Identifier columns are never matched.
"""
from __future__ import annotations

import logging

from src.dashboard.helpers import filter_readable_tables
from src.datasets import hidden

from . import store
from .logs import log_failure

__all__ = ["add_matches", "like_pattern", "MAX_TERM", "MAX_ADDED"]

MAX_TERM = 80
MAX_ADDED = 200
_log = logging.getLogger(__name__)


def like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Both subqueries are tied to the outer row's owner (x.owner_id = m.owner_id): a main-table name shared by two owners
# can never pull in the other owner's table.
_SQL_METADATA = (
    "SELECT x.main_table FROM _fd.metadata_tables x JOIN _fd.fair_metadata f ON f.dataset_id = x.id "
    "WHERE x.owner_id = m.owner_id AND (f.title ILIKE %s ESCAPE '\\' OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(f.subjects) s "
    "WHERE s ILIKE %s ESCAPE '\\'))"
)
_SQL_CONCEPTS = (
    "SELECT x.main_table FROM _fd.metadata_tables x JOIN _fd.std_reports r ON r.version_dataset_id = x.id "
    "WHERE x.owner_id = m.owner_id AND EXISTS (SELECT 1 FROM jsonb_array_elements(r.dictionary) e "
    "WHERE e->>'role' IS DISTINCT FROM 'identifier' "
    "AND (e->>'label' ILIKE %s ESCAPE '\\' OR e->>'code' ILIKE %s ESCAPE '\\'))"
)


def _tables(cur, sql, pattern):
    cur.execute(f"SELECT DISTINCT m.table_name FROM _fd.metadata_tables m WHERE m.main_table IN ({sql}) LIMIT %s",
                (pattern, pattern, MAX_ADDED))
    return [r[0] for r in cur.fetchall()]


def add_matches(cur, results, term, user_id, role) -> list:
    """``results`` plus the readable datasets whose title, subjects or standard concepts match ``term``."""
    term = (term or "").strip()
    results = list(results)
    if not term or len(term) > MAX_TERM:
        return results
    try:
        cur.execute("SAVEPOINT fair_search")          # a failure below must not abort the caller's transaction
        if not store.tables_ready(cur):
            cur.execute("RELEASE SAVEPOINT fair_search")
            return results
        pattern = like_pattern(term)
        found = _tables(cur, _SQL_METADATA, pattern)
        try:
            cur.execute("SAVEPOINT fair_search_concepts")
            found += _tables(cur, _SQL_CONCEPTS, pattern)      # std tables may be missing: that only costs the concepts
            cur.execute("RELEASE SAVEPOINT fair_search_concepts")
        except Exception:  # noqa: BLE001
            cur.execute("ROLLBACK TO SAVEPOINT fair_search_concepts")
        found = filter_readable_tables(cur, list(dict.fromkeys(found)), user_id, role)
        if found:
            hide = hidden.hidden_tables_for(cur, user_id, fail_closed=True)
            found = [t for t in found if t not in hide]
        cur.execute("RELEASE SAVEPOINT fair_search")
    except Exception as exc:  # noqa: BLE001 — including HiddenLookupError: add nothing rather than something unchecked
        log_failure(_log, "the FAIR part of the search", exc)
        try:
            cur.execute("ROLLBACK TO SAVEPOINT fair_search")
        except Exception:  # noqa: BLE001
            _log.warning("rollback to savepoint failed", exc_info=True)
        return results
    return results + [t for t in found if t not in results]
