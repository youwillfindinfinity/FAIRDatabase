"""Delete-my-history drops the user's demo datasets first (no database)."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from plugins.pipeline_demo import loading, recorder, routes as demo_routes
from src.auth import decorators


class Cur:
    def execute(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self): self.commits = 0
    def cursor(self): return Cur()
    def commit(self): self.commits += 1
    def rollback(self): pass
    def close(self): pass


@pytest.fixture
def client(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(loading, "demo_dataset_ids", lambda cur, uid: [1, 2])      # the FAIR leftovers check has its own tests
    monkeypatch.setattr(loading, "assert_fair_erased", lambda cur, ids: None)
    monkeypatch.setattr(loading, "assert_gdpr_erased", lambda cur, ids, owner: None)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "c@test.com"
    return c, db


def test_datasets_are_dropped_before_the_sessions_and_the_audit_row_is_written(client, monkeypatch):
    c, db = client
    calls = []
    monkeypatch.setattr(loading, "drop_user_demo_datasets", lambda cur, uid: calls.append("datasets") or 2)
    monkeypatch.setattr(recorder, "purge_owner", lambda cur, uid: calls.append("sessions"))
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: calls.append("audit"))
    assert c.post("/demo/history/delete").status_code == 302
    assert calls == ["datasets", "sessions", "audit"] and db.commits == 1


def test_a_failure_commits_nothing(client, monkeypatch):
    c, db = client

    def boom(cur, uid):
        raise RuntimeError("db")

    monkeypatch.setattr(loading, "drop_user_demo_datasets", boom)
    assert c.post("/demo/history/delete").status_code == 500 and db.commits == 0


def test_the_confirmation_text_says_that_the_datasets_go_too(client):
    c, _ = client
    html = c.get("/demo/stories").get_data(as_text=True)
    assert "demo datasets" in html and "Delete my demo history and demo data" in html


def test_the_audit_row_records_the_real_dataset_count(client, monkeypatch):
    c, db = client
    seen = []
    monkeypatch.setattr(loading, "drop_user_demo_datasets", lambda cur, uid: 0)
    monkeypatch.setattr(recorder, "purge_owner", lambda cur, uid: None)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: seen.append(k["after"]))
    assert c.post("/demo/history/delete").status_code == 302
    assert seen[0]["datasets"] == 0


def test_copies_that_cannot_be_looked_up_stop_the_delete_with_a_plain_message(client, monkeypatch):
    c, db = client

    def cannot(cur, uid):
        raise loading.DerivedLookupFailed("secret detail")

    monkeypatch.setattr(loading, "drop_user_demo_datasets", cannot)
    purged = []
    monkeypatch.setattr(recorder, "purge_owner", lambda cur, uid: purged.append(1))
    r = c.post("/demo/history/delete")
    assert r.status_code == 302 and db.commits == 0 and not purged
    with c.session_transaction() as s:
        messages = [m for _, m in s.get("_flashes", [])]
    assert messages == ["Your demo history could not be fully deleted; nothing was removed. Try again or ask an admin."]


def test_leftover_fair_rows_stop_the_delete_loudly_and_nothing_is_committed_or_purged(client, monkeypatch):
    c, db = client
    checked = []

    def leftover(cur, ids):
        checked.append(list(ids))
        raise loading.kf.EraseIncomplete("FAIR rows remain in _fd.fair_scores secret")

    monkeypatch.setattr(loading, "assert_fair_erased", leftover)
    monkeypatch.setattr(loading, "drop_user_demo_datasets", lambda cur, uid: 2)
    purged = []
    monkeypatch.setattr(recorder, "purge_owner", lambda cur, uid: purged.append(1))
    r = c.post("/demo/history/delete")
    assert r.status_code == 302 and db.commits == 0 and not purged and checked == [[1, 2]]
    with c.session_transaction() as s:
        messages = [m for _, m in s.get("_flashes", [])]
    assert messages == ["Your demo history could not be fully deleted; nothing was removed. Try again or ask an admin."]
    assert not any("secret" in m for m in messages)


def test_the_ids_are_read_before_the_datasets_are_dropped(client, monkeypatch):
    c, db = client
    order = []
    monkeypatch.setattr(loading, "demo_dataset_ids", lambda cur, uid: order.append("ids") or [5])
    monkeypatch.setattr(loading, "drop_user_demo_datasets", lambda cur, uid: order.append("drop") or 1)
    monkeypatch.setattr(loading, "assert_fair_erased", lambda cur, ids: order.append(("check", list(ids))))
    monkeypatch.setattr(loading, "assert_gdpr_erased", lambda cur, ids, owner: order.append(("gdpr", list(ids), owner)))
    monkeypatch.setattr(recorder, "purge_owner", lambda cur, uid: None)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)
    assert c.post("/demo/history/delete").status_code == 302
    assert order[:3] == ["ids", "drop", ("check", [5])] and order[3][:2] == ("gdpr", [5]) and order[3][2]   # the owner is passed


def test_leftover_gdpr_rows_stop_the_delete_loudly_and_nothing_is_committed_or_purged(client, monkeypatch):
    c, db = client
    checked = []

    def leftover(cur, ids, owner):
        checked.append(list(ids))
        raise loading.kg.EraseIncomplete("GDPR rows remain in _fd.gdpr_assessments secret")

    monkeypatch.setattr(loading, "assert_gdpr_erased", leftover)
    monkeypatch.setattr(loading, "drop_user_demo_datasets", lambda cur, uid: 2)
    purged = []
    monkeypatch.setattr(recorder, "purge_owner", lambda cur, uid: purged.append(1))
    r = c.post("/demo/history/delete")
    assert r.status_code == 302 and db.commits == 0 and not purged and checked == [[1, 2]]
    with c.session_transaction() as s:
        messages = [m for _, m in s.get("_flashes", [])]
    assert messages == ["Your demo history could not be fully deleted; nothing was removed. Try again or ask an admin."]
    assert not any("secret" in m for m in messages)
