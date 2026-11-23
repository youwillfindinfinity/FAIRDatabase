"""CSRF on the demo forms (no database needed)."""
import pytest

from app import create_app


@pytest.fixture
def csrf_app(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "abcdefghijklmnopqrstuvwxyz123456")
    app = create_app()
    app.config["CSRF_ENABLED"] = True
    return app


def test_post_without_token_is_rejected(csrf_app):
    client = csrf_app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "someone"
    assert client.post("/demo/sessions", data={"story": "pfas"}).status_code == 400


def test_start_page_token_only_with_the_guest_form(csrf_app, monkeypatch):
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "hosted")
    csrf_app.config["GUEST_ACCOUNTS"] = True
    html = csrf_app.test_client().get("/demo/").get_data(as_text=True)
    assert 'name="csrf_token"' in html and 'action="/auth/guest"' in html
    csrf_app.config["GUEST_ACCOUNTS"] = False
    html = csrf_app.test_client().get("/demo/").get_data(as_text=True)
    assert 'name="csrf_token"' not in html and "/auth/login" in html
