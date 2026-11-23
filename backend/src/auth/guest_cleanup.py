"""Purge expired guest accounts at start-up and every hour (design section 14.1).

Several workers may run this; a Postgres advisory lock makes sure only one of
them purges at a time.
"""
from __future__ import annotations

import threading

from config import get_db, supabase_extension

from .guest import purge_expired_guests

__all__ = ["run_purge_once", "start_purge_thread"]

_LOCK_KEY = 7_242_017  # constant: one purge at a time across workers


def run_purge_once(app, purge=None, admin=None) -> int:
    """Purge expired guests once. Returns how many were purged (0 if locked out)."""
    purge = purge or purge_expired_guests
    with app.app_context():
        db = get_db()
        if db is None:
            return 0
        with db.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK_KEY,))
            got_lock = cur.fetchone()[0]
        if not got_lock:
            return 0
        try:
            return purge(admin or supabase_extension.client.auth.admin, db)
        finally:
            with db.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
            db.commit()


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
