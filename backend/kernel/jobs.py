"""One background job per user for plugins (training runs). See ``plugins/horizontal_fl``.

``start(owner, fn, *args)`` runs ``fn(db, *args)`` on a daemon thread with its OWN database connection inside an app context, and
returns False (nothing started) when that owner already has a job running: one heavy job per guest at a time. The job writes its
progress to the database as it goes; it cannot emit trace events (a thread has no request): the page that polls for progress
does. Whatever ``fn`` raises is logged as the exception class only (a message could hold a value).

A job that dies with the process leaves its task marked running: readers treat a run with no progress for ``STALE_SECONDS``
as failed.
"""
from __future__ import annotations

import logging
import threading

from flask import current_app

__all__ = ["STALE_SECONDS", "start", "running", "add_announcer", "announce"]

STALE_SECONDS = 600
_announcers: list = []
_log = logging.getLogger(__name__)
_lock = threading.Lock()
_threads: dict = {}


def _connect():
    from config import init_db
    db = init_db()
    if db is None:                                   # init_db answers None when there is no connection: a job cannot run then
        raise RuntimeError("no database connection")
    return db


def add_announcer(fn) -> None:
    """Register ``fn(db, owner)``: it emits the trace events of work that finished while nothing was polling (a plugin's job)."""
    if fn not in _announcers:
        _announcers.append(fn)


def announce(db, owner) -> None:
    """Let every announcer emit what is pending for ``owner``; called when a page that shows the work loads. Never raises."""
    for fn in list(_announcers):
        try:
            fn(db, owner)
        except Exception as exc:  # noqa: BLE001 — the class only; a page must load
            _log.error("announcing pending work failed: %s", type(exc).__name__)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass


def running(owner) -> bool:
    with _lock:
        t = _threads.get(str(owner))
        return bool(t and t.is_alive())


def start(owner, fn, *args) -> bool:
    key = str(owner)
    app = current_app._get_current_object()

    def body():
        db = None
        try:
            with app.app_context():
                db = _connect()
                fn(db, *args)
        except Exception as exc:  # noqa: BLE001 — the class only
            _log.error("background job failed: %s", type(exc).__name__)
        finally:
            try:
                if db is not None:
                    db.close()
            except Exception:  # noqa: BLE001
                pass
            with _lock:
                if _threads.get(key) is threading.current_thread():
                    del _threads[key]

    with _lock:                                       # the check, the registration and the start are one step: no second job slips in
        t = _threads.get(key)
        if t and t.is_alive():
            return False
        t = threading.Thread(target=body, name=f"job-{key[:8]}", daemon=True)
        _threads[key] = t
        t.start()
    return True
