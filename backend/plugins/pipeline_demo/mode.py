"""Hosted or local demo (design section 3.1).

Unset means ``local`` (a developer's own install). An unrecognised value falls back to
``hosted``, the restrictive mode, so a typo on a public server cannot open own-file
uploads.
"""
import logging

from flask import current_app, has_app_context

from kernel.env import get as env_get

MODES = ("hosted", "local")
_log = logging.getLogger(__name__)
_warned: set = set()


def demo_mode() -> str:
    raw = env_get("FAIRDB_DEMO_MODE")
    if raw is None or not raw.strip():
        return "local"
    value = raw.strip().lower()
    if value in MODES:
        return value
    if value not in _warned:
        _warned.add(value)
        _log.warning("Unknown FAIRDB_DEMO_MODE %r; using 'hosted'", raw)
    return "hosted"


def guest_accounts_enabled() -> bool:
    """The core's ``GUEST_ACCOUNTS`` config is the single source of truth inside an app."""
    if has_app_context():
        return bool(current_app.config.get("GUEST_ACCOUNTS"))
    return (env_get("FAIRDB_GUEST_ACCOUNTS") or "false").strip().lower() in ("1", "true", "yes")
