"""Guest sessions and POST /auth/guest without a database or Supabase."""
from types import SimpleNamespace

import pytest
from flask import Blueprint, Flask, session

from src.auth import decorators, guest, routes as auth_routes


@pytest.fixture
def app(monkeypatch):
    from config import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    app = Flask(__name__)
    app.secret_key = "test"
    app.config.update(TESTING=True, GUEST_ACCOUNTS=True, GUEST_TTL_HOURS=24, GUEST_MAX_ACTIVE=200)
    main = Blueprint("main_routes", __name__)
    main.add_url_rule("/", "index", lambda: "home")
    app.register_blueprint(main)
    dash = Blueprint("dashboard_routes", __name__)
    dash.add_url_rule("/dashboard/", "dashboard", lambda: "dash")
    app.register_blueprint(dash)
    app.register_blueprint(auth_routes.routes, url_prefix="/auth")

    @app.route("/protected")
    @decorators.login_required()
    def protected():
        return "ok"

    @app.route("/guest-ok")
    @decorators.login_required("tester", "curator")
    def guest_ok():
        return "ok"

    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "_load_role", lambda user_id: "tester")
    return app


def _as_guest(client):
    with client.session_transaction() as sess:
        sess["user"], sess["email"], sess["is_guest"] = "g1", "guest-x@guest.invalid", True


def test_active_guest_passes(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    client = app.test_client()
    _as_guest(client)
    assert client.get("/guest-ok").get_data(as_text=True) == "ok"


def test_tester_guest_is_denied_a_bare_login_required_route(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    client = app.test_client()
    _as_guest(client)
    assert client.get("/protected").status_code == 403


def test_tester_guest_passes_a_route_that_lists_tester(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    client = app.test_client()
    _as_guest(client)
    resp = client.get("/guest-ok")
    assert resp.status_code == 200 and resp.get_data(as_text=True) == "ok"


def test_visualizer_still_passes_a_bare_route(app, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda user_id: "visualizer")
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "u1"
    assert client.get("/protected").status_code == 200


def test_unknown_guest_state_is_503_and_keeps_the_session(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: None)
    client = app.test_client()
    _as_guest(client)
    assert client.get("/guest-ok").status_code == 503
    with client.session_transaction() as sess:
        assert sess["user"] == "g1"


def test_expired_or_purged_guest_is_signed_out(app, monkeypatch):
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: False)
    client = app.test_client()
    _as_guest(client)
    resp = client.get("/guest-ok")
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


def _route_stubs(monkeypatch, count=0, create=None):
    made = []
    monkeypatch.setattr(
        auth_routes, "supabase_extension",
        SimpleNamespace(client=SimpleNamespace(auth=SimpleNamespace(admin="ADMIN"))),
    )
    monkeypatch.setattr(auth_routes, "get_db", lambda: "DB")
    monkeypatch.setattr(auth_routes, "active_guest_count", lambda db: count)

    def default(admin, db, ttl):
        made.append((admin, db, ttl))
        return "g1", "guest-x@guest.invalid"

    monkeypatch.setattr(auth_routes, "create_guest", create or default)
    return made


def test_guest_route_is_503_when_full(app, monkeypatch):
    made = _route_stubs(monkeypatch, count=200)
    resp = app.test_client().post("/auth/guest")
    assert resp.status_code == 503 and made == []


def test_guest_route_is_503_without_a_database(app, monkeypatch):
    made = _route_stubs(monkeypatch)
    monkeypatch.setattr(auth_routes, "get_db", lambda: None)
    assert app.test_client().post("/auth/guest").status_code == 503 and made == []


def test_guest_route_is_503_when_creation_fails(app, monkeypatch):
    def boom(admin, db, ttl):
        raise RuntimeError("supabase down")

    _route_stubs(monkeypatch, create=boom)
    assert app.test_client().post("/auth/guest").status_code == 503


def test_signed_in_real_user_gets_no_guest(app, monkeypatch):
    made = _route_stubs(monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "u1"
    resp = client.post("/auth/guest", data={"next": "/demo/board"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/board")
    assert made == []
    with client.session_transaction() as sess:
        assert sess["user"] == "u1" and "is_guest" not in sess


def test_login_drops_the_guest_flag(app, monkeypatch):
    from src.auth import form

    auth = SimpleNamespace(
        sign_in_with_password=lambda creds: SimpleNamespace(user=SimpleNamespace(id="u2"))
    )
    monkeypatch.setattr(
        form, "supabase_extension", SimpleNamespace(client=SimpleNamespace(auth=auth))
    )
    client = app.test_client()
    _as_guest(client)
    with app.test_request_context("/auth/login", method="POST",
                                  data={"email": "a@b.c", "password": "x"}):
        from flask import session as s
        s.update({"user": "g1", "is_guest": True, "demo_session_id": 7})
        form.LoginHandler().handle_auth()
        assert s["user"] == "u2" and "is_guest" not in s
        assert "demo_session_id" not in s


def test_guest_route_starts_a_guest_session(app, monkeypatch):
    made = _route_stubs(monkeypatch)
    client = app.test_client()
    resp = client.post("/auth/guest", data={"next": "https://evil.example/"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/")
    assert made == [("ADMIN", "DB", 24)]
    with client.session_transaction() as sess:
        assert sess["user"] == "g1" and sess["is_guest"] is True


def test_guest_route_is_404_when_disabled(app):
    app.config["GUEST_ACCOUNTS"] = False
    assert app.test_client().post("/auth/guest").status_code == 404


def test_returning_active_guest_keeps_their_account(app, monkeypatch):
    made = _route_stubs(monkeypatch)
    monkeypatch.setattr(auth_routes, "guest_is_active", lambda db, uid: True)
    client = app.test_client()
    _as_guest(client)
    resp = client.post("/auth/guest", data={"next": "/demo/board"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/board")
    assert made == []
    with client.session_transaction() as sess:
        assert sess["user"] == "g1"


def test_role_and_account_helpers_are_separate(app, monkeypatch):
    from flask import g

    with app.test_request_context():
        g.role = "tester"
        assert guest.is_tester() and not guest.is_guest_account()
        session["is_guest"] = True
        assert guest.is_guest_account()
        g.role = "visualizer"
        assert not guest.is_tester()
