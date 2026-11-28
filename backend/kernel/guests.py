"""Guest accounts for plugins (pipeline demo design, section 3.2).

``on_purge(fn)`` registers ``fn(cur, user_id)`` to delete what a guest created
when the guest expires. ``is_guest_account()`` tells whether the current session is a
temporary guest account; ``is_tester()`` whether the current user has the ``tester`` role
(a guest account always does, a registered user may be promoted to it). The
``tester_*_error`` helpers return the 400 message when a tester exceeds a demo cap.
"""
from flask import g

from src.auth import tester as _tester
from src.auth.guest import is_guest_account, is_tester, register_purge_hook as on_purge
from src.auth.tester import (
    tester_arch_error,
    tester_budget_error,
    tester_cap_error,
    tester_task_limit_error,
    tester_task_types_error,
)


def promote_to_tester(user_id) -> bool:
    """Make a visualizer a tester on ``g.db``; False (never an error) when not possible."""
    return _tester.promote_to_tester(g.db, user_id)


def is_already_tester(user_id) -> bool:
    """True when ``user_id`` already has the tester role on ``g.db`` (False on any error)."""
    return _tester.is_tester_in_db(g.db, user_id)


__all__ = [
    "is_already_tester", "is_guest_account", "is_tester", "on_purge", "promote_to_tester",
    "tester_arch_error", "tester_budget_error", "tester_cap_error", "tester_task_limit_error",
    "tester_task_types_error",
]
