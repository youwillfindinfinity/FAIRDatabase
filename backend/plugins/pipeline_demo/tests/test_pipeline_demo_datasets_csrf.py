"""The dataset routes need the CSRF token (no database)."""
import pytest

from app import create_app


@pytest.fixture
def csrf_client(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "abcdefghijklmnopqrstuvwxyz123456")
    app = create_app()
    app.config["CSRF_ENABLED"] = True
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = "someone"
    return c


@pytest.mark.parametrize("path", [
    "/demo/datasets/load", "/demo/datasets/add-site", "/demo/datasets/use-example",
    "/demo/datasets/7/identifiers",
])
def test_post_without_a_token_is_rejected(csrf_client, path):
    assert csrf_client.post(path, data={"example": "x", "reviewed": "on"}).status_code == 400
