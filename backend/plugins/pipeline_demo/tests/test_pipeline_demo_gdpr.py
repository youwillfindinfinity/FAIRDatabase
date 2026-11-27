"""The demo's side of GDPR: board links and Show me hooks, protected copies on the board, the leftover check (no database)."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from plugins.pipeline_demo import loading, routes as demo_routes
from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.story import load_stories
from src.auth import decorators

USER = str(uuid.uuid4())


class Cur:
    def __init__(self, tables=True, rows=None, fail=False):
        self.tables, self.rows, self.fail, self.sql, self.params, self.last = tables, rows or [], fail, [], [], []
    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text); self.params.append(params)
        if self.fail and not text.startswith("SELECT to_regclass"):
            raise RuntimeError("boom")
        self.last = [(params[0],)] if text.startswith("SELECT to_regclass") and self.tables else (
            [(None,)] if text.startswith("SELECT to_regclass") else self.rows)
    def fetchall(self): return list(self.last)
    def fetchone(self): return self.last[0] if self.last else None
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self, cur): self.cur, self.rollbacks = cur, 0
    def cursor(self): return self.cur
    def commit(self): pass
    def rollback(self): self.rollbacks += 1
    def close(self): pass


def test_the_leftover_check_goes_through_the_kernel_facade(monkeypatch):
    seen = []
    monkeypatch.setattr(loading.kg, "assert_erased", lambda cur, ids, owner: seen.append((list(ids), owner)))
    loading.assert_gdpr_erased(Cur(), (1, 2), 'u1')
    assert seen == [([1, 2], 'u1')]
    loading.assert_gdpr_erased(Cur(), (), 'u1')
    assert seen[-1] == ([], 'u1')


def test_datasets_the_drop_skipped_keep_their_gdpr_rows_and_are_not_checked(monkeypatch, caplog):
    seen = []
    monkeypatch.setattr(loading.kg, "assert_erased", lambda cur, ids, owner: seen.append((list(ids), owner)))
    cur = Cur(rows=[(2, "shared_tbl")])                       # id 2 still has its catalogue row: the table is shared
    with caplog.at_level("WARNING"):
        loading.assert_gdpr_erased(cur, [1, 2, 3], 'u1')
    assert seen == [([1, 3], 'u1')] and cur.params[0] == ([1, 2, 3],)
    assert any("shared_tbl" in r.getMessage() and "GDPR" in r.getMessage() for r in caplog.records)
    assert not any("u1" in r.getMessage() for r in caplog.records)


def test_a_real_leftover_of_a_dropped_dataset_still_stops_the_deletion(monkeypatch):
    def leftover(cur, ids, owner):
        raise loading.kg.EraseIncomplete("GDPR rows remain in _fd.gdpr_noise_runs")
    monkeypatch.setattr(loading.kg, "assert_erased", leftover)
    with pytest.raises(loading.kg.EraseIncomplete):
        loading.assert_gdpr_erased(Cur(rows=[(2, "shared_tbl")]), [1, 2], 'u1')


def test_protected_copies_are_empty_without_the_tables_or_on_error_and_otherwise_read_per_owner(monkeypatch):
    assert loading.protected_copies(DB(Cur(tables=False)), "u1", [1]) == {}
    monkeypatch.setattr(loading.kg, "latest_protections", lambda cur, owner, ids: {7: 99} if owner == "u1" else {})
    assert loading.protected_copies(DB(Cur()), "u1", [7]) == {7: 99}

    def boom(cur, owner, ids):
        raise RuntimeError("db")
    monkeypatch.setattr(loading.kg, "latest_protections", boom)
    db = DB(Cur())
    assert loading.protected_copies(db, "u1", [7]) == {} and db.rollbacks == 1


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB(Cur()))
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    story = load_stories()["pfas"]
    done = {"load-data", "find-identifiers", "map-terms", "harmonise-units"}
    monkeypatch.setattr(demo_routes, "_session_context", lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, story, done))
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 6, "first_table": "t_p1"},
        {"site": "Harbourview Clinic", "role": "main", "table_name": "u", "dataset_id": 8, "first_table": "u_p1"}])
    monkeypatch.setattr(loading, "unit_conversion_dataset", lambda *a: None)
    monkeypatch.setattr(loading, "fair_scores", lambda db, owner, ids: {})
    monkeypatch.setattr(loading, "protected_copies", lambda db, owner, ids: {})
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = USER, "c@test.com", 9
    return c


def test_the_gdpr_link_goes_to_the_standardised_copy_and_the_hook_to_the_first_dataset_that_has_one(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {8: 21})
    html = client.get("/demo/board").get_data(as_text=True)
    assert 'href="/gdpr/21/risk"' in html and 'href="/gdpr/6/risk"' in html          # a copy where there is one, else the dataset
    hooked = html[html.index('data-guide="gdpr"') - 60:html.index('data-guide="gdpr"')]
    assert html.count('data-guide="gdpr"') == 1 and "/gdpr/21/risk" in hooked
    assert 'href="/gdpr/21/noise"' in html and html.count('data-guide="gdpr-noise"') == 1


def test_without_any_copy_the_hook_goes_to_the_first_dataset(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    html = client.get("/demo/board").get_data(as_text=True)
    hooked = html[html.index('data-guide="gdpr"') - 60:html.index('data-guide="gdpr"')]
    assert html.count('data-guide="gdpr"') == 1 and "/gdpr/6/risk" in hooked


def test_a_protected_copy_is_linked_from_the_board(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {8: 21})
    monkeypatch.setattr(loading, "protected_copies", lambda db, owner, ids: {21: 77})
    html = client.get("/demo/board").get_data(as_text=True)
    assert 'href="/gdpr/protected/77"' in html and "protected copy" in html
