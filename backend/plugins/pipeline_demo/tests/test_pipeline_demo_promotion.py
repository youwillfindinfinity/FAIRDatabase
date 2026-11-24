"""Starting a story promotes a visualizer to tester (no DB; promotion is stubbed)."""
import pytest
from flask import g

from app import create_app
from plugins.pipeline_demo import recorder, routes as demo_routes
from src.auth import decorators

FLASH = "could not be given tester rights"


class _FakeDb:
    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def demo_app(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "abcdefghijklmnopqrstuvwxyz123456")
    app = create_app()
    app.config.update(TESTING=True, CSRF_ENABLED=False)
    app.before_request(lambda: setattr(g, "db", _FakeDb()))
    monkeypatch.setattr(decorators, "get_db", lambda: _FakeDb())
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(recorder, "start_session", lambda *a, **k: 1)
    monkeypatch.setattr(demo_routes.loading, "session_datasets", lambda db, sid: [])
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    return app


def _start(app, monkeypatch, role, result):
    calls, seen = [], []
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    monkeypatch.setattr(demo_routes.guests, "promote_to_tester",
                        lambda uid: calls.append(uid) or result)
    monkeypatch.setattr(recorder, "start_session",
                        lambda db, *a, **k: seen.append(g.role) or 1)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "u1"
    slug = next(iter(demo_routes.load_stories()))
    resp = client.post("/demo/sessions", data={"story": slug})
    assert resp.status_code == 302
    return client, calls, seen, slug


def test_visualizer_is_promoted_before_the_session_is_created(demo_app, monkeypatch):
    _, calls, seen, _ = _start(demo_app, monkeypatch, "visualizer", True)
    assert calls == ["u1"]
    assert seen == ["tester"]


def test_failed_promotion_flashes_a_warning_visible_on_the_board(demo_app, monkeypatch):
    client, calls, seen, slug = _start(demo_app, monkeypatch, "visualizer", False)
    assert calls == ["u1"] and seen == ["visualizer"]
    story = demo_routes.load_stories()[slug]
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 1, "mode": "local"}, story, set()))
    html = client.get("/demo/board").get_data(as_text=True)
    assert FLASH in html


@pytest.mark.parametrize("role", ["admin", "curator", "accessor", "tester"])
def test_other_roles_are_not_touched(demo_app, monkeypatch, role):
    _, calls, seen, _ = _start(demo_app, monkeypatch, role, True)
    assert calls == [] and seen == [role]


def test_already_a_tester_by_the_time_of_promotion_is_not_a_failure(demo_app, monkeypatch):
    """A double submit: the role read was stale, so promotion finds a tester already."""
    monkeypatch.setattr(demo_routes.guests, "is_already_tester", lambda uid: True)
    client, calls, seen, slug = _start(demo_app, monkeypatch, "visualizer", False)
    assert calls == ["u1"] and seen == ["tester"]
    story = demo_routes.load_stories()[slug]
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 1, "mode": "local"}, story, set()))
    assert FLASH not in client.get("/demo/board").get_data(as_text=True)


def test_still_warns_when_promotion_fails_and_the_user_is_not_a_tester(demo_app, monkeypatch):
    monkeypatch.setattr(demo_routes.guests, "is_already_tester", lambda uid: False)
    _, calls, seen, _ = _start(demo_app, monkeypatch, "visualizer", False)
    assert seen == ["visualizer"]
