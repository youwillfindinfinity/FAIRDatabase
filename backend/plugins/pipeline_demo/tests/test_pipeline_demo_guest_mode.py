"""Guests stay in hosted mode; the start page warns once about a mismatched mode (no DB)."""
import logging

import pytest
from flask import g

from app import create_app
from plugins.pipeline_demo import recorder, routes as demo_routes
from src.auth import decorators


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
    app.config.update(TESTING=True, CSRF_ENABLED=False, GUEST_ACCOUNTS=True)
    app.before_request(lambda: setattr(g, "db", _FakeDb()))
    monkeypatch.setattr(decorators, "get_db", lambda: _FakeDb())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)
    return app


def _start(app, monkeypatch, role, mode_env, guest_account=False):
    modes = []
    monkeypatch.setenv("FAIRDB_DEMO_MODE", mode_env)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    monkeypatch.setattr(
        recorder, "start_session",
        lambda db, user, slug, mode, commit=True: modes.append(mode) or 1,
    )
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "u1"
        sess["is_guest"] = guest_account
    slug = next(iter(demo_routes.load_stories()))
    assert client.post("/demo/sessions", data={"story": slug}).status_code == 302
    return modes


def test_guest_account_is_hosted_even_in_local_mode(demo_app, monkeypatch):
    assert _start(demo_app, monkeypatch, "tester", "local", guest_account=True) == ["hosted"]


def test_registered_tester_follows_the_configured_mode(demo_app, monkeypatch):
    assert _start(demo_app, monkeypatch, "tester", "local") == ["local"]


def test_regular_user_follows_the_configured_mode(demo_app, monkeypatch):
    assert _start(demo_app, monkeypatch, "visualizer", "local") == ["local"]


def test_mode_warning_is_logged_once(demo_app, monkeypatch, caplog):
    monkeypatch.setattr(demo_routes, "_mode_warned", False)
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "local")
    client = demo_app.test_client()
    with caplog.at_level(logging.WARNING, logger=demo_routes.__name__):
        client.get("/demo/")
        client.get("/demo/")
    hits = [r for r in caplog.records if "FAIRDB_DEMO_MODE is not 'hosted'" in r.getMessage()]
    assert len(hits) == 1


def test_no_warning_in_hosted_mode(demo_app, monkeypatch, caplog):
    monkeypatch.setattr(demo_routes, "_mode_warned", False)
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "hosted")
    with caplog.at_level(logging.WARNING, logger=demo_routes.__name__):
        demo_app.test_client().get("/demo/")
    assert not [r for r in caplog.records if "FAIRDB_DEMO_MODE" in r.getMessage()]
