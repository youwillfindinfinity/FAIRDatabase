"""Guest accounts for plugins (pipeline demo design, section 3.2).

``on_purge(fn)`` registers ``fn(cur, user_id)`` to delete what a guest created
when the guest expires. ``is_guest_account()`` tells whether the current session is a
temporary guest account; ``is_tester()`` whether the current user has the ``tester`` role
(a guest account always does, a registered user may be promoted to it).
"""
from src.auth.guest import is_guest_account, is_tester, register_purge_hook as on_purge

__all__ = ["is_guest_account", "is_tester", "on_purge"]
