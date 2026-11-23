"""Guest accounts for plugins (pipeline demo design, section 3.2).

``on_purge(fn)`` registers ``fn(cur, user_id)`` to delete what a guest created
when the guest expires. ``is_guest()`` tells whether the current user is one.
"""
from src.auth.guest import is_guest, register_purge_hook as on_purge

__all__ = ["is_guest", "on_purge"]
