"""Purge expired guest accounts at start-up and every hour (design section 14.1).

Several workers may run this; a Postgres advisory lock makes sure only one of
them purges at a time.

The lock is a session-level advisory lock: the app must reach Postgres directly
or through a session-mode pooler, not a transaction-mode pooler (e.g.
Supavisor/pgbouncer on port 6543).
"""
from __future__ import annotations

import threading

from config import get_db, supabase_extension

from .guest import purge_expired_guests

__all__ = ["run_purge_once", "start_purge_thread", "install_purge_on_first_request"]

_LOCK_KEY = 7_242_017  # constant: one purge at a time across workers


def run_purge_once(app, purge=None, admin=None) -> int | None:
    """Purge expired guests once.

    Returns how many were purged, or None when the purge did not run (no
    database connection, or another worker holds the lock).
    """
    purge = purge or purge_expired_guests
    with app.app_context():
        db = get_db()
        if db is None:
            app.logger.warning("Guest purge skipped: no database connection")
            return None
        with db.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK_KEY,))
            got_lock = cur.fetchone()[0]
        if not got_lock:
            db.rollback()
            app.logger.info("Guest purge skipped: another worker is purging")
            return None
        try:
            return purge(admin or supabase_extension.client.auth.admin, db)
        except Exception:
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 — never mask the purge's own error
                app.logger.debug("rollback after a failed purge failed", exc_info=True)
            raise
        finally:
            try:
                with db.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
                db.commit()
            except Exception:  # noqa: BLE001 — never mask the purge's own error
                db.rollback()
                app.logger.warning(
                    "Could not release the guest purge lock; it is released when the connection closes"
                )


def start_purge_thread(app, interval_s: float = 3600, stop: threading.Event | None = None):
    stop = stop or threading.Event()

    def loop():
        while not stop.is_set():
            try:
                n = run_purge_once(app)
                if n:
                    app.logger.info("Purged %d expired guest account(s)", n)
            except Exception:  # noqa: BLE001
                app.logger.exception("Guest purge failed")
            stop.wait(interval_s)

    thread = threading.Thread(target=loop, name="guest-purge", daemon=True)
    thread.start()
    return thread


def install_purge_on_first_request(app, interval_s: float = 3600):
    """Start the purge thread when the app serves its first request (never for CLI commands)."""
    started = threading.Lock()
    state = {"done": False}

    @app.before_request
    def _start_guest_purge_once():
        if state["done"]:
            return
        with started:
            if not state["done"]:
                try:
                    start_purge_thread(app, interval_s=interval_s)
                except Exception:  # noqa: BLE001 — never break the request; retry on the next one
                    app.logger.exception("Could not start the guest purge thread")
                else:
                    state["done"] = True
