"""The admin console warns when patient identifiers are not pseudonymised with a key (no database)."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.admin import routes as admin_routes
from src.auth import decorators
from src.privacy import pseudonym


@pytest.fixture
def client(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=True)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")

    class Handler:
        ctx = {"user_email": "a@test.com", "current_path": "/admin/users", "users": [], "allowed_roles": [],
               "current_user_id": "x"}
        def load(self): return self
    monkeypatch.setattr(admin_routes, "UserListHandler", Handler)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "a@test.com"
    return c


def test_no_key_shows_the_warning_without_any_key_text(client, monkeypatch):
    monkeypatch.delenv(pseudonym.ENV_NAME, raising=False)
    html = client.get("/admin/users").get_data(as_text=True)
    assert 'id="pseudonym-key-warning"' in html and "not set" in html and "make-pseudonym-key.sh" in html


def test_a_weak_key_shows_the_warning_and_a_good_key_shows_none_and_the_key_never_appears(client, monkeypatch):
    monkeypatch.setenv(pseudonym.ENV_NAME, "short-secret")
    html = client.get("/admin/users").get_data(as_text=True)
    assert 'id="pseudonym-key-warning"' in html and "too short" in html and "short-secret" not in html
    good = "k" * 16 + "0123456789abcdef"
    monkeypatch.setenv(pseudonym.ENV_NAME, good)
    html = client.get("/admin/users").get_data(as_text=True)
    assert "pseudonym-key-warning" not in html and good not in html


def test_only_admins_see_the_page(client, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    assert client.get("/admin/users").status_code == 403
