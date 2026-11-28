"""Fixtures only (the shared constants are in fl_helpers.py): an app whose database is a stub and a signed-in curator."""
import os
import secrets

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.auth import decorators
from fl_helpers import USER


class Cur:
    def execute(self, sql, params=()): pass
    def fetchone(self): return None
    def fetchall(self): return []
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self): self.commits = self.rollbacks = 0
    def cursor(self): return Cur()
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1
    def close(self): pass


@pytest.fixture
def ctx(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    client.db = db
    return client
