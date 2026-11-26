"""Temporary guest accounts for the hosted pipeline demo (design section 3.2).

A guest is a real Supabase account with an address that can never receive mail
(``.invalid``, RFC 2606), the ``tester`` role and an expiry time. Nobody ever sees
its password; the session is the only way in. On expiry, every registered purge
hook removes what the guest created, then the role row, the guest row and the
Supabase account are deleted, all or nothing.
"""
from __future__ import annotations

import logging
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import g, session

from src.datasets.purge import drop_owned_datasets

__all__ = [
    "GUEST_EMAIL_DOMAIN",
    "active_guest_count",
    "create_guest",
    "guest_is_active",
    "expired_guests",
    "purge_guest",
    "purge_expired_guests",
    "register_purge_hook",
    "register_post_purge_hook",
    "is_guest_account",
    "is_tester",
    "safe_next",
]

GUEST_EMAIL_DOMAIN = "guest.invalid"

_log = logging.getLogger(__name__)
_purge_hooks: list = []
_post_purge_hooks: list = []


def register_purge_hook(fn) -> None:
    """``fn(cur, user_id)`` deletes what ``user_id`` created; runs in the purge transaction."""
    if fn not in _purge_hooks:
        _purge_hooks.append(fn)


def register_post_purge_hook(fn) -> None:
    """``fn(cur, user_id)`` runs in the purge transaction after the guest's datasets were dropped: a place to check
    that nothing is left behind and to raise (which rolls the whole purge back) when something is."""
    if fn not in _post_purge_hooks:
        _post_purge_hooks.append(fn)


def is_tester() -> bool:
    """True when the current user has the ``tester`` role (a guest account or a promoted user)."""
    return getattr(g, "role", None) == "tester"


def is_guest_account() -> bool:
    """True when the current session is a temporary one-click guest account."""
    return bool(session.get("is_guest"))


def safe_next(value, default="/demo/") -> str:
    """Only same-site paths; anything else falls back to ``default``."""
    if (
        not value
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(c) < 0x21 or ord(c) == 0x7F for c in value)
    ):
        return default
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return default
    return value


def create_guest(auth_admin, db, ttl_hours, now=None):
    """Create a guest account with the ``tester`` role. Returns ``(user_id, email)``."""
    email = f"guest-{uuid.uuid4().hex[:12]}@{GUEST_EMAIL_DOMAIN}"
    resp = auth_admin.create_user(
        {"email": email, "password": secrets.token_urlsafe(32), "email_confirm": True}
    )
    user_id = str(resp.user.id)
    now = now or datetime.now(timezone.utc)
    try:
        with db.cursor() as cur:
            cur.execute(
                "INSERT INTO _fd.user_roles (user_id, role) VALUES (%s, 'tester') "
                "ON CONFLICT (user_id) DO UPDATE SET role = 'tester'",
                (user_id,),
            )
            cur.execute(
                "INSERT INTO _fd.guest_accounts (user_id, expires_at) VALUES (%s, %s)",
                (user_id, now + timedelta(hours=ttl_hours)),
            )
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            _log.exception("rollback failed while creating guest %s", user_id)
        try:
            auth_admin.delete_user(user_id)  # no account without its guest row
        except Exception:  # noqa: BLE001
            _log.exception("could not delete half-created guest account %s", user_id)
        raise
    return user_id, email


def active_guest_count(db) -> int:
    """Number of unexpired guests. Fails closed: a huge number on error."""
    try:
        with db.cursor() as cur:
            cur.execute("SELECT count(*) FROM _fd.guest_accounts WHERE expires_at > now()")
            return int(cur.fetchone()[0])
    except Exception:  # noqa: BLE001
        db.rollback()
        return sys.maxsize


def guest_is_active(db, user_id) -> bool | None:
    """True while the guest exists and has not expired, False once it is gone.

    None means the check could not be made (query error, after a rollback).
    """
    try:
        with db.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM _fd.guest_accounts WHERE user_id = %s AND expires_at > now()",
                (user_id,),
            )
            return cur.fetchone() is not None
    except Exception:  # noqa: BLE001
        db.rollback()
        return None


def expired_guests(db, now=None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    with db.cursor() as cur:
        cur.execute(
            "SELECT user_id FROM _fd.guest_accounts WHERE expires_at <= %s ORDER BY expires_at",
            (now,),
        )
        return [str(r[0]) for r in cur.fetchall()]


def _delete_account(auth_admin, user_id) -> None:
    try:
        auth_admin.delete_user(user_id)
    except Exception as exc:  # noqa: BLE001
        if getattr(exc, "status", None) == 404 or getattr(exc, "code", None) == "user_not_found":
            return  # already gone: the purge can finish
        raise


def purge_guest(auth_admin, db, user_id) -> None:
    """Delete everything of one guest. Commits only if the account is deleted too."""
    try:
        with db.cursor() as cur:
            for hook in list(_purge_hooks):
                hook(cur, user_id)
            drop_owned_datasets(cur, user_id)
            for hook in list(_post_purge_hooks):
                hook(cur, user_id)
            cur.execute("DELETE FROM _fd.user_roles WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM _fd.guest_accounts WHERE user_id = %s", (user_id,))
        _delete_account(auth_admin, user_id)
        db.commit()
    except Exception:
        db.rollback()
        raise


def purge_expired_guests(auth_admin, db, now=None) -> int:
    """Purge every expired guest; one failure does not stop the others."""
    done = 0
    for user_id in expired_guests(db, now):
        try:
            purge_guest(auth_admin, db, user_id)
            done += 1
        except Exception:  # noqa: BLE001
            _log.exception("could not purge guest %s", user_id)
    return done
