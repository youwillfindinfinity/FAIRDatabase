"""The dashboard search calls the FAIR search after its column search (stubs, no database); the CRLF file stays CRLF."""
import os
import secrets
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.auth import decorators
from src.dashboard import routes as dashboard_routes

ROUTES = Path(dashboard_routes.__file__)


def test_the_dashboard_routes_file_keeps_its_windows_line_endings():
    raw = ROUTES.read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n") > 700 and b"\n" not in raw.replace(b"\r\n", b"")


class Cur:
    def execute(self, sql, params=()): pass
    def fetchall(self): return [("cols_p1",)]
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def cursor(self): return Cur()
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


@pytest.fixture
def client(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=True)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "tester")
    monkeypatch.setattr(dashboard_routes, "filter_readable_tables", lambda cur, tables, user, role: list(tables))
    monkeypatch.setattr(dashboard_routes, "_manageable_datasets", lambda conn: {})
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "t@test.com"
    return c


def test_the_search_adds_the_fair_matches_after_the_column_matches_with_the_callers_identity(client, monkeypatch):
    seen = []

    def add(cur, results, term, user, role):
        seen.append((list(results), term, role))
        return results + ["fair_p1"]
    monkeypatch.setattr(dashboard_routes.fair_search, "add_matches", add)
    html = client.post("/dashboard/search", data={"search": "gut"}).get_data(as_text=True)
    assert seen == [(["cols_p1"], "gut", "tester")]
    assert "fair_p1" in html and "cols_p1" in html


def test_the_plain_get_does_not_touch_the_fair_search(client, monkeypatch):
    monkeypatch.setattr(dashboard_routes.fair_search, "add_matches", lambda *a: pytest.fail("not for a plain listing"))
    assert client.get("/dashboard/search").status_code == 200
