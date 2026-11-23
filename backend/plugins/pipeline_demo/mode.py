"""Hosted or local demo (design section 3.1).

Unset means ``local`` (a developer's own install). An unrecognised value falls back to
``hosted``, the restrictive mode, so a typo on a public server cannot open own-file
uploads.
"""
import logging

from kernel.env import get as env_get

MODES = ("hosted", "local")
_log = logging.getLogger(__name__)


def demo_mode() -> str:
    raw = env_get("FAIRDB_DEMO_MODE")
    if raw is None or not raw.strip():
        return "local"
    value = raw.strip().lower()
    if value in MODES:
        return value
    _log.warning("Unknown FAIRDB_DEMO_MODE %r; using 'hosted'", raw)
    return "hosted"


def guest_accounts_enabled() -> bool:
    return (env_get("FAIRDB_GUEST_ACCOUNTS") or "false").strip().lower() in ("1", "true", "yes")
