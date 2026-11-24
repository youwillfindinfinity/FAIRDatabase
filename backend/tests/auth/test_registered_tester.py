"""Registered testers keep visualizer access; temporary guest accounts stay locked down."""
import pytest
from flask import Blueprint, Flask

from src.auth import decorators


@pytest.fixture
def app(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "test"
    app.config.update(TESTING=True)
    main = Blueprint("main_routes", __name__)
    main.add_url_rule("/", "index", lambda: "home")
    app.register_blueprint(main)

    @app.route("/open")
    @decorators.login_required()
    def open_route():
        return "ok"

    @app.route("/admin-only")
    @decorators.login_required("admin")
    def admin_only():
        return "ok"

    @app.route("/viz")
    @decorators.login_required("visualizer", "accessor")
    def viz():
        return "ok"

    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    return app


def _client(app, monkeypatch, role, guest=False):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"] = "u1", "u1@test.com"
        if guest:
            s["is_guest"] = True
    return client


def test_registered_tester_passes_a_role_less_route(app, monkeypatch):
    assert _client(app, monkeypatch, "tester").get("/open").status_code == 200


def test_temporary_guest_tester_is_refused_a_role_less_route(app, monkeypatch):
    assert _client(app, monkeypatch, "tester", guest=True).get("/open").status_code == 403


@pytest.mark.parametrize("guest", [False, True])
def test_tester_is_refused_an_admin_only_route(app, monkeypatch, guest):
    assert _client(app, monkeypatch, "tester", guest).get("/admin-only").status_code == 403


@pytest.mark.parametrize("guest", [False, True])
def test_tester_is_refused_a_route_listing_other_roles(app, monkeypatch, guest):
    assert _client(app, monkeypatch, "tester", guest).get("/viz").status_code == 403


def test_legacy_guest_role_is_refused_a_role_less_route(app, monkeypatch):
    assert _client(app, monkeypatch, "guest").get("/open").status_code == 403


def test_visualizer_is_unchanged(app, monkeypatch):
    c = _client(app, monkeypatch, "visualizer")
    assert c.get("/open").status_code == 200
    assert c.get("/viz").status_code == 200
    assert c.get("/admin-only").status_code == 403


def test_temporary_guest_tester_can_open_the_dashboard(monkeypatch):
    import os, secrets
    os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))
    import app as app_module

    class _Db:
        def cursor(self): raise AssertionError("no db use expected")
        def rollback(self): pass
        def commit(self): pass
        def close(self): pass

    real = app_module.create_app()
    real.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **kw: _Db())
    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "tester")
    client = real.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"], s["is_guest"] = "u1", "g@guest.invalid", True
    for path in ("/dashboard/", "/dashboard/return_to_dashboard"):
        assert client.get(path).status_code != 403, path
