"""Start page, sessions, board, state and events APIs."""
import pytest

from app import get_db
from kernel.trace import TraceEvent
from plugins.pipeline_demo import recorder


def test_start_page_for_visitors_offers_login(app, monkeypatch):
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "local")
    html = app.test_client().get("/demo/").get_data(as_text=True)
    assert "Three Rivers PFAS Consortium" in html
    assert "/auth/login" in html and "/auth/guest" not in html


def test_start_page_for_visitors_on_the_hosted_demo_offers_a_guest_account(app, monkeypatch):
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "hosted")
    monkeypatch.setenv("FAIRDB_GUEST_ACCOUNTS", "true")
    html = app.test_client().get("/demo/").get_data(as_text=True)
    assert 'action="/auth/guest"' in html


class TestSignedIn:
    def test_full_flow(self, app, logged_in_user):
        client, user = logged_in_user
        resp = client.get("/demo/")
        assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/stories")
        assert "Start this story" in client.get("/demo/stories").get_data(as_text=True)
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
