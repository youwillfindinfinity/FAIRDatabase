"""Hosted or local demo (design section 3.1)."""
from kernel.env import get as env_get

MODES = ("hosted", "local")


def demo_mode() -> str:
    value = (env_get("FAIRDB_DEMO_MODE") or "local").strip().lower()
    return value if value in MODES else "local"


def guest_accounts_enabled() -> bool:
    return (env_get("FAIRDB_GUEST_ACCOUNTS") or "false").strip().lower() in ("1", "true", "yes")
