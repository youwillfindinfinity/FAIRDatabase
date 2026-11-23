"""Sessions, events and mission completion against the real database."""
import uuid
from pathlib import Path

import pytest

from app import get_db
from kernel.loader import _apply_sql_files, _connect
from kernel.trace import TraceEvent
from plugins.pipeline_demo import recorder
from plugins.pipeline_demo.plugin import PLUGIN

OWNER = str(uuid.uuid4())


@pytest.fixture
def db(app):
    conn = _connect(app)
    sql_dir = Path(__file__).resolve().parents[1] / "sql"
    _apply_sql_files(app, conn, sorted(str(p) for p in sql_dir.glob("*.sql")),
                     table_prefix=PLUGIN.table_prefix)
    conn.close()
    with app.app_context():
        db = get_db()
        yield db
        db.rollback()
        with db.cursor() as cur:
            recorder.purge_owner(cur, OWNER)
        db.commit()


def test_events_complete_missions_in_story_order(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    events = [
        TraceEvent("standardise.mapping_saved", "Mapped.", {"mapped_columns": 4}),  # act 2: locked
        TraceEvent("intake.dataset_loaded", "Loaded 1,200 rows.", {"rows": 1200}),
        TraceEvent("intake.pseudonyms_viewed", "IDs hashed.", {"example_before": "P-1"},
                   data_fields=("example_before",)),
    ]
    assert recorder.record_events(db, sid, OWNER, events) == ["load-data", "hashed-ids"]
    assert recorder.completed_missions(db, sid) == {"load-data", "hashed-ids"}
    logged = recorder.events_after(db, sid, 0)
    assert [e["event"] for e in logged] == [e.event for e in events]
    assert recorder.events_after(db, sid, logged[-1]["id"]) == []


def test_events_latest_returns_the_newest_in_ascending_order(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    events = [TraceEvent("some.drawer_only_event", f"Step {i}.", {"i": i}) for i in range(5)]
    recorder.record_events(db, sid, OWNER, events)
    everything = recorder.events_after(db, sid, 0)
    newest = recorder.events_latest(db, sid, 3)
    assert [e["id"] for e in newest] == [e["id"] for e in everything[-3:]]
    assert [e["plain"] for e in newest] == ["Step 2.", "Step 3.", "Step 4."]
    assert len(recorder.events_latest(db, sid, 0)) == 1  # clamped to 1
    assert len(recorder.events_latest(db, sid, 999)) == 5


def test_events_for_someone_elses_session_are_dropped(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    ev = TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 1})
    assert recorder.record_events(db, sid, str(uuid.uuid4()), [ev]) == []
    assert recorder.events_after(db, sid, 0) == []


def test_starting_a_new_session_ends_the_old_one(db):
    first = recorder.start_session(db, OWNER, "pfas", "local")
    second = recorder.start_session(db, OWNER, "pfas", "local")
    with db.cursor() as cur:
        cur.execute("SELECT id FROM _fd.pipeline_demo_sessions "
                    "WHERE owner_id = %s AND ended_at IS NULL", (OWNER,))
        assert [r[0] for r in cur.fetchall()] == [second]
    assert first != second


def test_purge_removes_sessions_with_their_events_and_progress(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    recorder.record_events(db, sid, OWNER,
                           [TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 1})])
    with db.cursor() as cur:
        recorder.purge_owner(cur, OWNER)
    db.commit()
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM _fd.pipeline_demo_events WHERE session_id = %s", (sid,))
        assert cur.fetchone()[0] == 0


def test_guest_purge_also_removes_the_demo_audit_rows(db):
    from kernel import audit
    from flask import g

    g.db = db
    audit.record("pipeline_demo_sessions", actor=OWNER, action="create", after={"x": 1})
    audit.record("other_plugin_things", actor=OWNER, action="create", after={"x": 1})
    db.commit()
    sql = "SELECT count(*) FROM _fd.plugin_audit WHERE actor = %s AND resource = %s"
    try:
        with db.cursor() as cur:
            recorder.purge_owner(cur, OWNER)  # a user's own erasure keeps the audit
            cur.execute(sql, (OWNER, "pipeline_demo_sessions"))
            assert cur.fetchone()[0] == 1
            recorder.purge_guest_owner(cur, OWNER)
            cur.execute(sql, (OWNER, "pipeline_demo_sessions"))
            assert cur.fetchone()[0] == 0
            cur.execute(sql, (OWNER, "other_plugin_things"))
            assert cur.fetchone()[0] == 1
    finally:
        db.rollback()
        with db.cursor() as cur:
            cur.execute("DELETE FROM _fd.plugin_audit WHERE actor = %s", (OWNER,))
        db.commit()


def _ctx(app, user, role="user"):
    ctx = app.test_request_context("/")
    ctx.push()
    from flask import g

    g.user, g.role = user, role
    return ctx


def test_same_completing_event_twice_completes_once(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    ev = TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 1})
    assert recorder.record_events(db, sid, OWNER, [ev]) == ["load-data"]
    assert recorder.record_events(db, sid, OWNER, [ev]) == []


def test_unclean_payload_is_sanitised_and_does_not_drop_the_batch(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    bad = TraceEvent("some.drawer_only_event", "Odd.",
                     {"x": float("nan"), ("a", 1): "v\u0000w"})
    good = TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 1})
    assert recorder.record_events(db, sid, OWNER, [bad, good]) == ["load-data"]
    logged = recorder.events_after(db, sid, 0)
    assert [e["event"] for e in logged] == ["some.drawer_only_event", "intake.dataset_loaded"]
    assert logged[0]["technical"] == {"x": None, "('a', 1)": "vw"}


def test_load_session_checks_ownership(app, db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    ctx = _ctx(app, OWNER)
    try:
        assert recorder.load_session(db, sid)["id"] == sid
        with pytest.raises(FileNotFoundError):
            recorder.load_session(db, -1)
    finally:
        ctx.pop()
    ctx = _ctx(app, str(uuid.uuid4()))
    try:
        with pytest.raises(PermissionError):
            recorder.load_session(db, sid)
    finally:
        ctx.pop()


def test_end_session_by_another_owner_does_nothing(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    recorder.end_session(db, sid, str(uuid.uuid4()))
    with db.cursor() as cur:
        cur.execute("SELECT ended_at FROM _fd.pipeline_demo_sessions WHERE id = %s", (sid,))
        assert cur.fetchone()[0] is None


def test_acts_unlock_across_batches(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    act1 = [
        TraceEvent("intake.dataset_loaded", "L.", {"rows": 1200}),
        TraceEvent("intake.identifiers_reviewed", "R.", {"direct": 1}),
        TraceEvent("intake.pseudonyms_viewed", "H.", {"example_before": "P-1"},
                   data_fields=("example_before",)),
    ]
    assert recorder.record_events(db, sid, OWNER, act1[:1]) == ["load-data"]
    mapped = TraceEvent("standardise.mapping_saved", "M.", {"mapped_columns": 4})
    assert recorder.record_events(db, sid, OWNER, [mapped]) == []  # act 2 still locked
    assert recorder.record_events(db, sid, OWNER, act1[1:]) == ["find-identifiers", "hashed-ids"]
    assert recorder.record_events(db, sid, OWNER, [mapped]) == ["map-terms"]


def test_unique_index_prevents_two_open_sessions(db):
    import psycopg2

    recorder.start_session(db, OWNER, "pfas", "local")
    with pytest.raises(psycopg2.IntegrityError):
        with db.cursor() as cur:
            cur.execute("INSERT INTO _fd.pipeline_demo_sessions (owner_id, story_slug, mode) "
                        "VALUES (%s, 'pfas', 'local')", (OWNER,))
    db.rollback()


def test_an_event_whose_insert_fails_is_skipped_and_the_batch_continues(db):
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    bad = TraceEvent("intake.dataset_loaded", None, {"rows": 1})  # plain is NOT NULL
    good = TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 1})
    assert recorder.record_events(db, sid, OWNER, [bad, good]) == ["load-data"]
    logged = recorder.events_after(db, sid, 0)
    assert [e["plain"] for e in logged] == ["Loaded."]


def test_event_cap_stops_storing_but_missions_still_complete(db, monkeypatch):
    monkeypatch.setattr(recorder, "_MAX_EVENTS", 1)
    sid = recorder.start_session(db, OWNER, "pfas", "local")
    first = TraceEvent("some.drawer_only_event", "One.", {"i": 1})
    second = TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 1})
    assert recorder.record_events(db, sid, OWNER, [first, second]) == ["load-data"]
    assert [e["plain"] for e in recorder.events_after(db, sid, 0)] == ["One."]
    assert recorder.completed_missions(db, sid) == {"load-data"}
