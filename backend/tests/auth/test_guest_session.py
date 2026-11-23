"""Guest sessions and POST /auth/guest without a database or Supabase."""
from types import SimpleNamespace

import pytest
from flask import Blueprint, Flask, session

from src.auth import decorators, routes as auth_routes


@pytest.fixture
def app(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "test"
    app.config.update(TESTING=True, GUEST_ACCOUNTS=True, GUEST_TTL_HOURS=24)
    main = Blueprint("main_routes", __name__)
    main.add_url_rule("/", "index", lambda: "home")
    app.register_blueprint(main)
    app.register_blueprint(auth_routes.routes, url_prefix="/auth")

    @app.route("/protected")
    @decorators.login_required()
    def protected():
        return "ok"

    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "_load_role", lambda user_id: "guest")
    return app


def _as_guest(client):
    with client.session_transaction() as sess:
        sess["user"], sess["email"], sess["is_guest"] = "g1", "guest-x@guest.invalid", True


def test_active_guest_passes(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    client = app.test_client()
    _as_guest(client)
    assert client.get("/protected").get_data(as_text=True) == "ok"


def test_expired_or_purged_guest_is_signed_out(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: False)
    client = app.test_client()
    _as_guest(client)
    resp = client.get("/protected")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/")
    with client.session_transaction() as sess:
        assert "user" not in sess


def test_normal_users_skip_the_guest_check(app, monkeypatch):
    called = []
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: called.append(uid) or False)
    monkeypatch.setattr(decorators, "_load_role", lambda user_id: "curator")
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "u1"
    assert client.get("/protected").get_data(as_text=True) == "ok"
    assert called == []


def test_guest_route_starts_a_guest_session(app, monkeypatch):
    made = []
    monkeypatch.setattr(
        auth_routes, "supabase_extension",
        SimpleNamespace(client=SimpleNamespace(auth=SimpleNamespace(admin="ADMIN"))),
    )
    monkeypatch.setattr(auth_routes, "get_db", lambda: "DB")
    monkeypatch.setattr(
        auth_routes, "create_guest",
        lambda admin, db, ttl: made.append((admin, db, ttl)) or ("g1", "guest-x@guest.invalid"),
    )
    client = app.test_client()
    resp = client.post("/auth/guest", data={"next": "https://evil.example/"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/")
    assert made == [("ADMIN", "DB", 24)]
    with client.session_transaction() as sess:
        assert sess["user"] == "g1" and sess["is_guest"] is True


def test_guest_route_is_404_when_disabled(app):
    app.config["GUEST_ACCOUNTS"] = False
    assert app.test_client().post("/auth/guest").status_code == 404
