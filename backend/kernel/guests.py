"""Guest accounts for plugins (pipeline demo design, section 3.2).

``on_purge(fn)`` registers ``fn(cur, user_id)`` to delete what a guest created
when the guest expires. ``is_guest_account()`` tells whether the current session is a
temporary guest account; ``is_tester()`` whether the current user has the ``tester`` role
(a guest account always does, a registered user may be promoted to it).
"""
from flask import g

from src.auth import tester as _tester
from src.auth.guest import is_guest_account, is_tester, register_purge_hook as on_purge


def promote_to_tester(user_id) -> bool:
    """Make a visualizer a tester on ``g.db``; False (never an error) when not possible."""
    return _tester.promote_to_tester(g.db, user_id)


__all__ = ["is_guest_account", "is_tester", "on_purge", "promote_to_tester"]
