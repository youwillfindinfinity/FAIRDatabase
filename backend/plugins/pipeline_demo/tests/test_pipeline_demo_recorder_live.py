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
