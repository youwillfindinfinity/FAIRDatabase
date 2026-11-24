"""Which pages a tester may open (no database).

The tester client is a temporary guest account (session ``is_guest``); a registered
tester keeps visualizer access to the role-less pages. Only the role gate is checked: an opened route must not answer 403 (it may
answer 302/400/404/500 because the stub database has no data), and every
route that must stay closed to testers must answer 403. A second pass
confirms visualizers are unchanged.
"""

import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.auth import decorators

TID = "00000000-0000-0000-0000-000000000001"

# (method, path) a tester may reach: they act on their own data only.
OPEN_FOR_TESTERS = [
    ("GET", "/dashboard/search"),
    ("GET", "/dashboard/display"),
    ("GET", "/dashboard/table_preview?table_name=t"),
    ("GET", "/data/data_generalization"),
    ("POST", "/data/consolidated_return"),
    ("GET", "/data/reset_generalization"),
    ("GET", "/data/download_generalized"),
    ("GET", "/data/p29score"),
    ("GET", "/data/upload_metadata/t"),
    ("POST", "/data/datasets/1/fl-enroll"),
    ("GET", "/privacy/privacy_processing"),
    ("GET", "/privacy/differential_privacy"),
    ("GET", "/privacy/fl-budget/1"),
    ("GET", "/visualization/dataset/t"),
    ("POST", "/fl/tasks"),
    ("GET", "/fl/tasks"),
    ("GET", f"/fl/tasks/{TID}"),
    ("POST", f"/fl/tasks/{TID}/cancel"),
    ("GET", f"/fl/tasks/{TID}/export"),
    ("GET", f"/fl/tasks/{TID}/rounds"),
    ("GET", f"/fl/tasks/{TID}/model"),
    ("POST", f"/fl/tasks/{TID}/simulate"),
    ("POST", "/vfl/tasks"),
    ("GET", "/vfl/tasks"),
    ("GET", f"/vfl/tasks/{TID}"),
    ("POST", f"/vfl/tasks/{TID}/parties"),
    ("POST", f"/vfl/tasks/{TID}/psi"),
    ("GET", f"/vfl/tasks/{TID}/psi/status"),
    ("POST", f"/vfl/tasks/{TID}/rounds/1/embeddings"),
    ("GET", f"/vfl/tasks/{TID}/rounds/1/gradients/a"),
    ("GET", f"/vfl/tasks/{TID}/model"),
    ("POST", f"/vfl/tasks/{TID}/simulate"),
    ("GET", f"/vfl/tasks/{TID}/export"),
]

# (method, path) that must stay closed to testers.
CLOSED_FOR_TESTERS = [
    ("GET", "/admin/users"),
    ("GET", "/admin/datasets/1/grants"),
    ("GET", "/visualization/"),
    ("POST", "/dashboard/update"),
    ("GET", "/model/ui"),
    ("POST", "/model/run"),
    ("GET", "/dashboard/upload"),
    ("POST", "/dashboard/upload"),
    ("GET", "/fl/ui"),
    ("POST", f"/fl/tasks/{TID}/rounds/1/gradients"),
    ("POST", f"/fl/tasks/{TID}/export-params"),
]


class _Cur:
    description = []

    _owned = False

    def execute(self, sql="", *a, **kw):
        # The stub user owns every dataset, so the own-data check passes and
        # only the role gate is under test.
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


def _as(client, monkeypatch, role, guest=False):
    monkeypatch.setattr(decorators, "_load_role", lambda _uid: role)
    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    with client.session_transaction() as s:
        s.clear()
        s["user"] = str(uuid.uuid4())
        s["email"] = f"{role}@test.com"
        if guest:
            s["is_guest"] = True


def _status(client, method, path):
    return client.open(path, method=method).status_code


@pytest.mark.parametrize("method,path", OPEN_FOR_TESTERS)
def test_tester_is_let_in(client, monkeypatch, method, path):
    _as(client, monkeypatch, "tester", guest=True)
    assert _status(client, method, path) != 403, f"tester refused at {method} {path}"


@pytest.mark.parametrize("method,path", CLOSED_FOR_TESTERS)
def test_tester_stays_out(client, monkeypatch, method, path):
    _as(client, monkeypatch, "tester", guest=True)
    assert _status(client, method, path) == 403, f"tester let into {method} {path}"


@pytest.mark.parametrize("method,path", [
    ("GET", "/visualization/"),
    ("GET", "/fl/ui"),
])
def test_registered_tester_keeps_visualizer_pages(client, monkeypatch, method, path):
    _as(client, monkeypatch, "tester")
    assert _status(client, method, path) != 403, f"registered tester refused at {method} {path}"


@pytest.mark.parametrize("method,path", [
    ("GET", "/admin/users"),
    ("GET", "/admin/datasets/1/grants"),
    ("POST", "/admin/datasets/1/grants"),
    ("POST", "/admin/datasets/1/grants/some-user/revoke"),
])
@pytest.mark.parametrize("guest", [False, True])
def test_tester_never_reaches_admin_or_grants(client, monkeypatch, method, path, guest):
    _as(client, monkeypatch, "tester", guest=guest)
    assert _status(client, method, path) == 403, f"tester let into {method} {path}"


@pytest.mark.parametrize("method,path,expected_forbidden", [
    ("GET", "/admin/users", True),
    ("GET", "/dashboard/search", True),
    ("GET", "/data/data_generalization", True),
    ("GET", "/privacy/privacy_processing", True),
    ("GET", "/fl/tasks", False),
    ("GET", "/vfl/tasks", False),
    ("POST", "/fl/tasks", True),
    ("POST", "/vfl/tasks", True),
])
def test_visualizer_unchanged(client, monkeypatch, method, path, expected_forbidden):
    _as(client, monkeypatch, "visualizer")
    assert (_status(client, method, path) == 403) is expected_forbidden


@pytest.mark.parametrize("path", ["/visualization/", "/fl/ui"])
def test_temporary_guest_is_refused_the_visualizer_pages(client, monkeypatch, path):
    _as(client, monkeypatch, "tester", guest=True)
    assert _status(client, "GET", path) == 403


@pytest.mark.parametrize("path", ["/visualization/", "/fl/ui"])
def test_registered_tester_is_not_refused_the_visualizer_pages(client, monkeypatch, path):
    _as(client, monkeypatch, "tester", guest=False)
    assert _status(client, "GET", path) != 403
