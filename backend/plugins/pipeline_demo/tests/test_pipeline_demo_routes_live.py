"""Start page, sessions, board, state and events APIs."""
import uuid

import pytest

from app import get_db
from kernel.trace import TraceEvent
from plugins.pipeline_demo import recorder


def _need_marker_table(app):
    """History delete reads the marker table; skip when sql/002_datasets.sql is not applied yet."""
    with app.app_context(), get_db().cursor() as cur:
        cur.execute("SELECT to_regclass('_fd.pipeline_demo_datasets')")
        if cur.fetchone()[0] is None:
            pytest.skip("_fd.pipeline_demo_datasets does not exist (002_datasets.sql not applied)")


def test_start_page_for_visitors_offers_login(app, monkeypatch):
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "local")
    html = app.test_client().get("/demo/").get_data(as_text=True)
    assert "Three Rivers PFAS Consortium" in html
    assert "/auth/login" in html and "/auth/guest" not in html


def test_start_page_for_visitors_on_the_hosted_demo_offers_a_guest_account(app, monkeypatch):
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "hosted")
    old = app.config.get("GUEST_ACCOUNTS")
    app.config["GUEST_ACCOUNTS"] = True
    try:
        html = app.test_client().get("/demo/").get_data(as_text=True)
    finally:
        app.config["GUEST_ACCOUNTS"] = old
    assert 'action="/auth/guest"' in html


class TestSignedIn:
    def test_full_flow(self, app, logged_in_user):
        _need_marker_table(app)
        client, user = logged_in_user
        try:
            resp = client.get("/demo/")
            assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/stories")
            assert "Full run-through" in client.get("/demo/stories").get_data(as_text=True)
            assert client.post("/demo/sessions", data={"story": "nope"}).status_code == 400

            resp = client.post("/demo/sessions", data={"story": "pfas"})
            assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/board")

            board = client.get("/demo/board").get_data(as_text=True)
            assert "The spreadsheets arrive" in board and "Load the consortium data" in board

            state = client.get("/demo/api/state").get_json()
            assert state["active"] and state["unlocked_acts"] == ["intake"]
            assert state["current"]["slug"] == "load-data"

            with client.session_transaction() as sess:
                sid = sess["demo_session_id"]
            with app.app_context():
                recorder.record_events(get_db(), sid, str(user.id),
                                       [TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 9})])
            state = client.get("/demo/api/state").get_json()
            assert "load-data" in state["completed"] and state["current"]["slug"] == "find-identifiers"

            events = client.get("/demo/api/events?after=0").get_json()["events"]
            assert events[0]["plain"] == "Loaded."

            filtered = client.get("/demo/board?pillar=fair").get_data(as_text=True)
            assert "Describe the dataset" in filtered and "Load the consortium data" not in filtered

            assert client.post("/demo/sessions/end").status_code == 302
            assert client.get("/demo/api/state").get_json() == {"active": False}

            assert client.post("/demo/history/delete").status_code == 302
            with app.app_context():
                with get_db().cursor() as cur:
                    cur.execute("SELECT count(*) FROM _fd.pipeline_demo_sessions WHERE owner_id = %s",
                                (str(user.id),))
                    assert cur.fetchone()[0] == 0
        finally:
            _cleanup_audit(app, user)

def _one(app, sql, args=()):
    with app.app_context():
        with get_db().cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()[0]


def _cleanup_audit(app, user):
    with app.app_context():
        db = get_db()
        with db.cursor() as cur:
            cur.execute("DELETE FROM _fd.plugin_audit WHERE actor = %s", (str(user.id),))
            recorder.purge_owner(cur, str(user.id))
        db.commit()


class TestEdges:
    def test_modes_ownership_ended_and_erasure(self, app, logged_in_user, monkeypatch):
        _need_marker_table(app)
        client, user = logged_in_user
        uid = str(user.id)
        foreign_owner = str(uuid.uuid4())
        foreign = None
        try:
            # hosted mode hides the local-only mission
            monkeypatch.setenv("FAIRDB_DEMO_MODE", "local")
            client.post("/demo/sessions", data={"story": "pfas"})
            local_total = client.get("/demo/api/state").get_json()["missions_total"]
            monkeypatch.setenv("FAIRDB_DEMO_MODE", "hosted")
            client.post("/demo/sessions", data={"story": "pfas"})
            assert client.get("/demo/api/state").get_json()["missions_total"] == local_total - 1
            board = client.get("/demo/board").get_data(as_text=True)
            assert "Add a second file as another site" not in board
            assert "aria-current" in board

            # unknown pillar shows every act
            bogus = client.get("/demo/board?pillar=bogus").get_data(as_text=True)
            assert "Load the consortium data" in bogus and "Describe the dataset" in bogus

            # a foreign session id in the cookie is dropped
            with app.app_context():
                foreign = recorder.start_session(get_db(), foreign_owner, "pfas", "local")
            with client.session_transaction() as sess:
                sess["demo_session_id"] = foreign
            assert client.get("/demo/api/state").get_json() == {"active": False}
            with client.session_transaction() as sess:
                assert "demo_session_id" not in sess
            assert "Continue your current story" not in client.get("/demo/stories").get_data(as_text=True)

            # an ended session in the cookie is inactive and records nothing
            client.post("/demo/sessions", data={"story": "pfas"})
            with client.session_transaction() as sess:
                sid = sess["demo_session_id"]
            client.post("/demo/sessions/end")
            with client.session_transaction() as sess:
                sess["demo_session_id"] = sid
            assert client.get("/demo/api/state").get_json() == {"active": False}
            with app.app_context():
                assert recorder.record_events(get_db(), sid, uid,
                                              [TraceEvent("intake.dataset_loaded", "x", {"rows": 1})]) == []
            assert _one(app, "SELECT count(*) FROM _fd.pipeline_demo_events WHERE session_id = %s", (sid,)) == 0

            # audit rows for create / update / delete
            actions = {}
            with app.app_context():
                with get_db().cursor() as cur:
                    cur.execute("SELECT action FROM _fd.plugin_audit "
                                "WHERE actor = %s AND resource = 'pipeline_demo_sessions'", (uid,))
                    actions = {r[0] for r in cur.fetchall()}
            assert {"create", "update"} <= actions

            # erasure removes events and progress too
            client.post("/demo/sessions", data={"story": "pfas"})
            with client.session_transaction() as sess:
                sid2 = sess["demo_session_id"]
            with app.app_context():
                recorder.record_events(get_db(), sid2, uid,
                                       [TraceEvent("intake.dataset_loaded", "x", {"rows": 1})])
            assert _one(app, "SELECT count(*) FROM _fd.pipeline_demo_progress WHERE session_id = %s", (sid2,)) == 1
            client.post("/demo/history/delete")
            for table in ("events", "progress"):
                assert _one(app, f"SELECT count(*) FROM _fd.pipeline_demo_{table} WHERE session_id = %s", (sid2,)) == 0
            assert _one(app, "SELECT count(*) FROM _fd.plugin_audit WHERE actor = %s "
                             "AND resource = 'pipeline_demo_sessions' AND action = 'delete'", (uid,)) == 1
        finally:
            with app.app_context():
                db = get_db()
                db.rollback()
                with db.cursor() as cur:
                    recorder.purge_owner(cur, foreign_owner)
                    recorder.purge_owner(cur, uid)
                db.commit()
            _cleanup_audit(app, user)

    def test_events_api_requires_login(self, app):
        assert app.test_client().get("/demo/api/events").status_code == 302
