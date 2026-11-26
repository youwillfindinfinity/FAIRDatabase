"""Tables that must not appear in a user's dataset lists (pipeline demo design, section 13).

A provider is ``provider(cur, user_id) -> set[str]`` of physical table names to hide
from that user. Providers fail open: an error is logged and the provider skipped,
because owner filtering already protects non-admins. Each provider runs inside a
savepoint so a failing query cannot abort the caller's transaction.
"""
from __future__ import annotations

import logging

__all__ = ["register_hidden_tables", "hidden_tables_for", "filter_hidden", "hidden_from_strangers", "HiddenLookupError", "clear"]

_log = logging.getLogger(__name__)
_providers: list = []


class HiddenLookupError(RuntimeError):
    """A provider failed while the answer had to be reliable (see ``hidden_from_strangers``)."""


def register_hidden_tables(provider) -> None:
    if provider not in _providers:
        _providers.append(provider)


def hidden_tables_for(cur, user_id, fail_closed=False) -> set:
    """Tables hidden from ``user_id``. A failing provider is skipped (fail open) unless ``fail_closed``."""
    hidden: set = set()
    for provider in list(_providers):
        try:
            cur.execute("SAVEPOINT hidden_tables")
            # a provider may offer a stricter variant (attribute ``fail_closed``) for callers that must not miss anything
            run = getattr(provider, "fail_closed", provider) if fail_closed else provider
            hidden |= set(run(cur, user_id) or ())
            cur.execute("RELEASE SAVEPOINT hidden_tables")
        except Exception:  # noqa: BLE001 — fail open, see module docstring
            _log.exception("hidden-tables provider %r failed; ignored", provider)
            try:
                cur.execute("ROLLBACK TO SAVEPOINT hidden_tables")
            except Exception:  # noqa: BLE001
                _log.warning("rollback to savepoint failed", exc_info=True)
            if fail_closed:
                raise HiddenLookupError("a hidden-tables provider failed") from None
    return hidden


def filter_hidden(cur, tables, user_id) -> list:
    tables = list(tables)
    if not tables or not _providers:
        return tables
    hide = hidden_tables_for(cur, user_id)
    return [t for t in tables if t not in hide]


def hidden_from_strangers(cur, tables) -> bool:
    """True when any of ``tables`` would be hidden from a user who owns nothing: that is demo data.

    Raises HiddenLookupError when a provider fails: the caller must then choose the safe default."""
    import uuid
    return bool(set(tables) & hidden_tables_for(cur, str(uuid.uuid4()), fail_closed=True))


def clear() -> None:
    """Forget every provider (tests)."""
    _providers.clear()
