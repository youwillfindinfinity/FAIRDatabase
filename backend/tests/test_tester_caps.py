"""Demo resource caps for testers: rounds, simulated sites and privacy budget (no database)."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.auth import decorators


class _Cur:
    description = []
    _owned = False

    def execute(self, sql="", *a, **kw):
        self._owned = "owner_id" in str(sql)

    def fetchall(self): return []
    def fetchone(self): return (1,) if self._owned else None
    def __enter__(self): return self
    def __exit__(self, *a): return False


class _DB:
    def cursor(self): return _Cur()
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


@pytest.fixture(scope="module")
def client():
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    return app.test_client()


@pytest.fixture(autouse=True)
def _stub_db(monkeypatch):
    monkeypatch.setattr(app_module, "get_db", lambda *a, **kw: _DB())
    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)


def _post(client, monkeypatch, role, path, payload):
    monkeypatch.setattr(decorators, "_load_role", lambda _uid: role)
    with client.session_transaction() as s:
        s.clear()
        s["user"] = str(uuid.uuid4())
        s["email"] = f"{role}@test.com"
    return client.post(path, json=payload)


BASE = {"dp_epsilon": 1.0, "rounds_total": 10}
# (path, field, over-limit value, at-limit value)
CAPS = [
    ("/fl/tasks", "rounds_total", 51, 50),
    ("/fl/tasks", "sim_n_clients", 11, 10),
    ("/vfl/tasks", "rounds_total", 51, 50),
    ("/vfl/tasks", "sim_n_clients", 11, 10),
    ("/vfl/tasks", "n_parties", 11, 10),
]


@pytest.mark.parametrize("path,field,over,at", CAPS)
def test_tester_over_the_cap_is_rejected(client, monkeypatch, path, field, over, at):
    resp = _post(client, monkeypatch, "tester", path, {**BASE, field: over})
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


@pytest.mark.parametrize("path,field,over,at", CAPS)
def test_tester_at_the_cap_is_not_rejected(client, monkeypatch, path, field, over, at):
    assert _post(client, monkeypatch, "tester", path, {**BASE, field: at}).status_code != 400


@pytest.mark.parametrize("path,field,over,at", CAPS)
def test_curator_over_the_cap_is_not_rejected(client, monkeypatch, path, field, over, at):
    assert _post(client, monkeypatch, "curator", path, {**BASE, field: over}).status_code != 400


ENROLL = "/data/datasets/1/fl-enroll"


def test_tester_enrol_budget_over_ten_is_rejected(client, monkeypatch):
    resp = _post(client, monkeypatch, "tester", ENROLL, {"total_budget": 10.5})
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


def test_tester_enrol_budget_at_ten_is_not_rejected(client, monkeypatch):
    assert _post(client, monkeypatch, "tester", ENROLL, {"total_budget": 10}).status_code != 400


def test_curator_enrol_budget_over_ten_is_not_rejected(client, monkeypatch):
    assert _post(client, monkeypatch, "curator", ENROLL, {"total_budget": 50}).status_code != 400
