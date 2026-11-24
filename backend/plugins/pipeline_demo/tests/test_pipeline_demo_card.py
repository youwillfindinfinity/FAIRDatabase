"""The dashboard card (no database)."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from plugins.pipeline_demo import routes as demo_routes
from src.auth import decorators


class DB:
    def cursor(self): raise AssertionError("no queries expected")
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


@pytest.fixture
def client(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "u@test.com"
    return c


@pytest.mark.parametrize("role", ["admin", "curator", "accessor", "visualizer"])
def test_card_with_the_pitch_and_a_start_button(client, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    monkeypatch.setattr(demo_routes, "_session_context", lambda: None)
    html = client.get("/dashboard/").get_data(as_text=True)
    assert "Start the guided demo" in html and 'href="/demo/stories"' in html
    assert "15" in html and "30 minutes" in html
    for pillar in ("GDPR", "FAIR", "Standardisation", "Federated learning"):
        assert pillar in html


def test_card_offers_resume_inside_a_session(client, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(demo_routes, "_session_context", lambda: ({"id": 1}, object(), set()))
    html = client.get("/dashboard/").get_data(as_text=True)
    assert "Resume" in html and 'href="/demo/board"' in html


def test_card_is_readable_in_both_themes(client, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(demo_routes, "_session_context", lambda: None)
    html = client.get("/dashboard/").get_data(as_text=True)
    start = html.index("pd-dashboard-card")
    card = html[start:start + 1500]
    assert "color:#111" in card and "background:#fff" in card   # explicit colours, no theme dependence


def test_failing_query_shows_start_and_rolls_back(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    rolled = []

    class BrokenDB(DB):
        def cursor(self): raise RuntimeError("aborted")
        def rollback(self): rolled.append(True)

    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: BrokenDB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = str(uuid.uuid4()), "u@test.com", 7
    html = c.get("/dashboard/").get_data(as_text=True)
    assert "Start the guided demo" in html and "Resume" not in html
    assert rolled
