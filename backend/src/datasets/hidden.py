"""Tables that must not appear in a user's dataset lists (pipeline demo design, section 13).

A provider is ``provider(cur, user_id) -> set[str]`` of physical table names to hide
from that user. Providers fail open: an error is logged and the provider skipped,
because owner filtering already protects non-admins. Each provider runs inside a
savepoint so a failing query cannot abort the caller's transaction.
"""
from __future__ import annotations

import logging

__all__ = ["register_hidden_tables", "hidden_tables_for", "filter_hidden", "hidden_from_strangers", "clear"]

_log = logging.getLogger(__name__)
_providers: list = []


def register_hidden_tables(provider) -> None:
    if provider not in _providers:
        _providers.append(provider)


def hidden_tables_for(cur, user_id) -> set:
    hidden: set = set()
    for provider in list(_providers):
        try:
            cur.execute("SAVEPOINT hidden_tables")
            hidden |= set(provider(cur, user_id) or ())
            cur.execute("RELEASE SAVEPOINT hidden_tables")
        except Exception:  # noqa: BLE001 — fail open, see module docstring
            _log.exception("hidden-tables provider %r failed; ignored", provider)
            try:
                cur.execute("ROLLBACK TO SAVEPOINT hidden_tables")
            except Exception:  # noqa: BLE001
                _log.warning("rollback to savepoint failed", exc_info=True)
    return hidden


def filter_hidden(cur, tables, user_id) -> list:
    tables = list(tables)
    if not tables or not _providers:
        return tables
    hide = hidden_tables_for(cur, user_id)
    return [t for t in tables if t not in hide]


def hidden_from_strangers(cur, tables) -> bool:
    """True when any of ``tables`` would be hidden from a user who owns nothing: that is demo data."""
    import uuid
    return bool(set(tables) & hidden_tables_for(cur, str(uuid.uuid4())))


def clear() -> None:
    """Forget every provider (tests)."""
    _providers.clear()
