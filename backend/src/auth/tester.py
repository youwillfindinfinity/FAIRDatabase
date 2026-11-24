"""Promote a registered visualizer to ``tester`` when they start a demo story.

Only a visualizer (or a user without a role row) is promoted; admins, curators,
accessors and existing testers keep their role, so nobody is ever downgraded.
"""
from __future__ import annotations

import logging

_log = logging.getLogger(__name__)

# Demo resource caps for testers (hosted demo; other roles are unlimited).
TESTER_MAX_ROUNDS = 50
TESTER_MAX_SIMULATED = 10
TESTER_MAX_EPSILON_BUDGET = 10.0


def tester_cap_error(role, rounds=None, **simulated) -> str | None:
    """Message for the 400 reply when a tester asks for more than the demo allows.

    ``rounds`` is capped at TESTER_MAX_ROUNDS; each keyword in ``simulated`` (a count of
    simulated clients, sites or parties) at TESTER_MAX_SIMULATED. None for other roles
    or when everything is within the limits.
    """
    if role != "tester":
        return None
    if rounds is not None and rounds > TESTER_MAX_ROUNDS:
        return (f"Demo limit: a tester task may have at most {TESTER_MAX_ROUNDS} rounds "
                f"(requested {rounds}).")
    for name, n in simulated.items():
        if n > TESTER_MAX_SIMULATED:
            return (f"Demo limit: a tester task may simulate at most {TESTER_MAX_SIMULATED} "
                    f"{name.replace('_', ' ')} (requested {n}).")
    return None


def _safe_rollback(db) -> None:
    try:
        db.rollback()
    except Exception:
        _log.warning("rollback after a failed tester promotion also failed", exc_info=True)


def promote_to_tester(db, user_id) -> bool:
    """Give ``user_id`` the ``tester`` role if they are a visualizer; True when promoted.

    One transaction: lock the role row, upsert the role, append to ``_fd.role_audit``.
    Never raises; any failure (for example a database whose ``_fd.user_role`` enum has
    no ``tester`` value) rolls back, logs a warning and returns False.
    """
    try:
        with db.cursor() as cur:
            cur.execute(
                "SELECT role::text FROM _fd.user_roles WHERE user_id = %s FOR UPDATE",
                (user_id,),
            )
            row = cur.fetchone()
            old_role = row[0] if row else None
            if old_role not in (None, "visualizer"):
                _safe_rollback(db)
                return False
            cur.execute(
                "INSERT INTO _fd.user_roles (user_id, role, assigned_by) "
                "VALUES (%s, 'tester'::_fd.user_role, %s) "
                "ON CONFLICT (user_id) DO UPDATE "
                "SET role = 'tester'::_fd.user_role, "
                "    assigned_by = EXCLUDED.assigned_by, "
                "    assigned_at = now() "
                "WHERE _fd.user_roles.role = 'visualizer'",
                (user_id, user_id),
            )
            if cur.rowcount != 1:
                # The role changed since the lock was read; leave it alone.
                _safe_rollback(db)
                return False
            cur.execute(
                "INSERT INTO _fd.role_audit "
                "(user_id, old_role, new_role, changed_by) VALUES "
                "(%s, %s::_fd.user_role, %s::_fd.user_role, %s)",
                (user_id, old_role, "tester", user_id),
            )
        db.commit()
        return True
    except Exception as exc:
        _safe_rollback(db)
        _log.warning("could not promote user %s to tester: %s", user_id, exc)
        return False
