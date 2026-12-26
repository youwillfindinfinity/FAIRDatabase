"""Demo sessions, the behind-the-scenes log and mission completion.

Trace events emitted during a request are buffered on ``g`` and written after
the view has finished (``flush_events``, registered as an after-request hook),
so recording an event never commits half of a feature's own transaction.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import logging
import math

from flask import g, has_request_context, request, session
from psycopg2.extras import RealDictCursor

from kernel.rbac import assert_owns

from .catalogue import EVENTS, check_technical
from .progress import newly_completed
from .story import load_stories

__all__ = [
    "start_session",
    "end_session",
    "load_session",
    "completed_missions",
    "events_after",
    "record_events",
    "warn_if_off_catalogue",
    "on_trace",
    "flush_events",
    "flush_now",
    "overlay_visible",
    "purge_owner",
    "discard_events",
    "event_mark",
    "preparing",
    "latest_progress",
    "purge_guest_owner",
]

_SESSIONS = "_fd.pipeline_demo_sessions"
_BUFFER = "_pipeline_demo_events"
_PREPARING = "_pipeline_demo_preparing"
_MODES = ("hosted", "local")
_MAX_EVENTS = 5000
_MAX_TEXT = 2000
_MAX_PLAIN = 1000
_log = logging.getLogger(__name__)


def _safe_rollback(db) -> None:
    try:
        db.rollback()
    except Exception:  # noqa: BLE001 — a dropped connection must not become a 500
        _log.debug("rollback failed", exc_info=True)


def _json_safe(value, limit=_MAX_TEXT):
    """A JSON-serialisable copy: no NaN/inf, no NUL, bounded strings, str keys."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        value = value.replace("\u0000", "")
        return value[:limit] + "\u2026" if len(value) > limit else value
    if isinstance(value, dict):
        return {_json_safe(k if isinstance(k, str) else str(k), 200): _json_safe(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v, limit) for v in value]
    return _json_safe(str(value), limit)


def start_session(db, owner_id, story_slug, mode, commit=True) -> int:
    """End the owner's open session, if any, and start a new one.

    With ``commit=False`` the transaction stays open for the caller.
    """
    if mode not in _MODES:
        raise ValueError(f"mode must be one of {_MODES}, got {mode!r}")
    try:
        with db.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(owner_id),))
            cur.execute(
                "UPDATE _fd.pipeline_demo_sessions SET ended_at = now() "
                "WHERE owner_id = %s AND ended_at IS NULL",
                (owner_id,),
            )
            cur.execute(
                "INSERT INTO _fd.pipeline_demo_sessions (owner_id, story_slug, mode) "
                "VALUES (%s, %s, %s) RETURNING id",
                (owner_id, story_slug, mode),
            )
            session_id = cur.fetchone()[0]
        if commit:
            db.commit()
    except Exception:
        _safe_rollback(db)
        raise
    return session_id


def end_session(db, session_id, owner_id, commit=True) -> bool:
    """End an open session of the owner; True when a row was ended."""
    with db.cursor() as cur:
        cur.execute(
            "UPDATE _fd.pipeline_demo_sessions SET ended_at = now() "
            "WHERE id = %s AND owner_id = %s AND ended_at IS NULL",
            (session_id, owner_id),
        )
        ended = cur.rowcount > 0
    if commit:
        db.commit()
    return ended


def load_session(db, session_id) -> dict:
    """The session row. Raises FileNotFoundError / PermissionError (admins bypass)."""
    with db.cursor() as cur:
        assert_owns(cur, _SESSIONS, "id", session_id)
    with db.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, owner_id, story_slug, mode, started_at, ended_at "
            "FROM _fd.pipeline_demo_sessions WHERE id = %s",
            (session_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise FileNotFoundError(f"demo session {session_id} not found")
    return dict(row)


def completed_missions(db, session_id) -> set:
    with db.cursor() as cur:
        cur.execute(
            "SELECT mission_slug FROM _fd.pipeline_demo_progress WHERE session_id = %s",
            (session_id,),
        )
        return {r[0] for r in cur.fetchall()}


def events_after(db, session_id, after_id=0, limit=100) -> list:
    """Events of a session after ``after_id``.

    Performs no access check: callers must call load_session first.
    """
    limit = max(1, min(int(limit), 200))
    with db.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, event, pillar, plain, technical, created_at "
            "FROM _fd.pipeline_demo_events WHERE session_id = %s AND id > %s "
            "ORDER BY id LIMIT %s",
            (session_id, after_id, limit),
        )
        rows = cur.fetchall()
    for r in rows:
        r["created_at"] = r["created_at"].isoformat()
    return [dict(r) for r in rows]


def events_latest(db, session_id, limit=50) -> list:
    """The newest ``limit`` events of a session, oldest first.

    Performs no access check: callers must call load_session first.
    """
    limit = max(1, min(int(limit), 200))
    with db.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, event, pillar, plain, technical, created_at "
            "FROM _fd.pipeline_demo_events WHERE session_id = %s "
            "ORDER BY id DESC LIMIT %s",
            (session_id, limit),
        )
        rows = cur.fetchall()
    rows.reverse()
    for r in rows:
        r["created_at"] = r["created_at"].isoformat()
    return [dict(r) for r in rows]


def warn_if_off_catalogue(ev) -> None:
    """Log a catalogued event whose payload does not match the catalogue.

    Events that are not in the catalogue are drawer-only and fine.
    """
    try:
        if ev.event not in EVENTS:
            return
        problems = check_technical(ev.event, ev.technical)
        if problems:
            _log.warning(
                "trace event %s does not match the catalogue: %s", ev.event, "; ".join(problems)
            )
    except Exception:  # noqa: BLE001 — checking must never break recording
        _log.debug("catalogue check failed", exc_info=True)


def _older_run(cur, ev, started_at) -> bool:
    """A training run created before this session started (announced late): it belongs to no mission of this session."""
    task_id = ev.technical.get("task_id")
    if ev.pillar != "fl" or not task_id or started_at is None:
        return False
    cur.execute("SAVEPOINT pd_run")
    try:
        cur.execute("SELECT to_regclass('_fd.fl_task_runs')")
        found = cur.fetchone()
        row = None
        if found and found[0]:
            cur.execute("SELECT created_at >= %s FROM _fd.fl_task_runs WHERE task_id = %s", (started_at, task_id))
            row = cur.fetchone()
        cur.execute("RELEASE SAVEPOINT pd_run")
    except Exception:  # noqa: BLE001
        cur.execute("ROLLBACK TO SAVEPOINT pd_run")
        _log.warning("could not tell when a training run started", exc_info=True)
        return False
    return row is not None and not row[0]


def record_events(db, session_id, owner_id, events) -> list:
    """Store ``events`` for the owner's session; return the missions they complete."""
    with db.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT story_slug, mode, started_at FROM _fd.pipeline_demo_sessions "
            "WHERE id = %s AND owner_id = %s AND ended_at IS NULL",
            (session_id, owner_id),
        )
        row = cur.fetchone()
    if row is None:
        _log.debug("demo session %s not found for its owner; events dropped", session_id)
        return []
    story = load_stories().get(row["story_slug"])
    completed = completed_missions(db, session_id)
    with db.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM _fd.pipeline_demo_events WHERE session_id = %s",
            (session_id,),
        )
        stored = cur.fetchone()[0]
    capped_logged = False
    newly = []
    with db.cursor() as cur:
        for ev in events:
            if _older_run(cur, ev, row.get("started_at")):
                continue
            warn_if_off_catalogue(ev)
            if stored >= _MAX_EVENTS:
                if not capped_logged:
                    _log.warning("demo session %s hit the %d event cap", session_id, _MAX_EVENTS)
                    capped_logged = True
            else:
                cur.execute("SAVEPOINT pd_ev")
                try:
                    cur.execute(
                        "INSERT INTO _fd.pipeline_demo_events "
                        "(session_id, event, pillar, plain, technical, data_fields) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (session_id, _json_safe(ev.event, 200), ev.pillar,
                         _json_safe(ev.plain, _MAX_PLAIN),
                         json.dumps(_json_safe(ev.technical)),
                         [str(f) for f in ev.data_fields]),
                    )
                    cur.execute("RELEASE SAVEPOINT pd_ev")
                    stored += 1
                except Exception:  # noqa: BLE001 — skip this event, keep the batch
                    cur.execute("ROLLBACK TO SAVEPOINT pd_ev")
                    _log.warning("skipped demo event %s", ev.event, exc_info=True)
            if story is None:
                continue
            for slug in newly_completed(story, completed, ev.event, ev.technical, row["mode"]):
                cur.execute(
                    "INSERT INTO _fd.pipeline_demo_progress (session_id, mission_slug) "
                    "VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING mission_slug",
                    (session_id, slug),
                )
                completed.add(slug)
                if cur.fetchone() is not None:
                    newly.append(slug)
    db.commit()
    return newly


def on_trace(ev) -> None:
    """kernel.trace listener: keep the event if this request is in a demo session."""
    if not has_request_context() or session.get("demo_session_id") is None:
        return
    buf = getattr(g, _BUFFER, None)
    if buf is None:
        buf = []
        setattr(g, _BUFFER, buf)
    if g.get(_PREPARING):       # a copy: listeners must not change the event they receive
        ev = dataclasses.replace(ev, technical={**ev.technical, "prepared": True})
    buf.append(ev)


def flush_events(response):
    """After-request hook: write the buffered events of this request.

    Events of failed requests (status >= 400) are dropped: that work was rolled
    back. Anything the view left uncommitted is rolled back first, so recording
    never commits it.
    """
    buf = getattr(g, _BUFFER, None) if has_request_context() else None
    if not buf:
        return response
    setattr(g, _BUFFER, [])
    if getattr(response, "status_code", 200) >= 400:
        _log.debug("dropping %d demo events of a failed request", len(buf))
        return response
    session_id = session.get("demo_session_id")
    owner_id = getattr(g, "user", None)
    db = getattr(g, "db", None)
    if session_id is None or owner_id is None or db is None:
        return response
    _safe_rollback(db)
    try:
        record_events(db, session_id, owner_id, buf)
    except Exception:  # noqa: BLE001 — never break the page for the demo log
        _safe_rollback(db)
        _log.exception("could not record demo events for session %s", session_id)
    return response


def flush_now() -> None:
    """Write the events buffered so far, for a view that shows what they complete in the same response."""
    flush_events(None)


def overlay_visible() -> bool:
    """Briefing bar and drawer: inside a demo session, on every page except /demo and its pages.

    The board is the exception: the Show me arrows point at the Hint and Behind the scenes
    buttons there, so the bar is shown on it too.
    """
    return (
        has_request_context()
        and session.get("demo_session_id") is not None
        and request.path != "/demo"
        and (request.path == "/demo/board" or not request.path.startswith("/demo/"))
    )


def discard_events(since=0) -> None:
    """Forget the events buffered in this request (from ``since``, an ``event_mark``): failed work was rolled back."""
    if has_request_context():
        setattr(g, _BUFFER, getattr(g, _BUFFER, [])[:since])


def event_mark() -> int:
    """How many events this request has buffered so far."""
    return len(getattr(g, _BUFFER, [])) if has_request_context() else 0


@contextlib.contextmanager
def preparing():
    """Events buffered inside are marked ``prepared``: the platform did the work for the user."""
    setattr(g, _PREPARING, True)
    try:
        yield
    finally:
        setattr(g, _PREPARING, False)


def latest_progress(db, owner_id) -> dict:
    """``{story slug: completed mission slugs}`` of the owner's newest session of each story."""
    with db.cursor() as cur:
        cur.execute(
            "SELECT s.story_slug, p.mission_slug FROM "
            "(SELECT DISTINCT ON (story_slug) story_slug, id FROM _fd.pipeline_demo_sessions "
            " WHERE owner_id = %s ORDER BY story_slug, started_at DESC, id DESC) s "
            "JOIN _fd.pipeline_demo_progress p ON p.session_id = s.id",
            (owner_id,),
        )
        out = {}
        for slug, mission in cur.fetchall():
            out.setdefault(slug, set()).add(mission)
    return out


def purge_owner(cur, user_id, *, include_audit=False) -> None:
    """Delete a user's demo data: progress and events go with their sessions (ON DELETE CASCADE).

    A user's own erasure keeps the audit rows of that erasure; the guest purge also drops them.
    """
    cur.execute("DELETE FROM _fd.pipeline_demo_sessions WHERE owner_id = %s", (user_id,))
    if include_audit:
        cur.execute(
            "DELETE FROM _fd.plugin_audit WHERE actor = %s AND resource LIKE 'pipeline_demo_%%'",
            (user_id,),
        )


def purge_guest_owner(cur, user_id) -> None:
    """Guest purge hook: the guest's demo data and its audit rows."""
    purge_owner(cur, user_id, include_audit=True)
