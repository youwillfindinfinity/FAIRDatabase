"""The demo's side of FAIR: the board link and its Show me hook, FAIR scores on the board, leftover checks (no database)."""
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
    def __init__(self, answers=None, fail_on=None, tables=True):
        self.answers, self.fail_on, self.tables, self.sql, self.params, self.rows = answers or {}, fail_on, tables, [], [], []

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("boom")
        if text.startswith("SELECT to_regclass"):
            self.rows = [(params[0],)] if self.tables else [(None,)]
        else:
            self.rows = next((r for p, r in self.answers.items() if text.startswith(p)), [])

    def fetchall(self): return list(self.rows)
    def fetchone(self): return self.rows[0] if self.rows else None
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self, cur): self.cur, self.rollbacks = cur, 0
    def cursor(self): return self.cur
    def commit(self): pass
    def rollback(self): self.rollbacks += 1
    def close(self): pass


def test_the_ids_to_check_include_the_standardised_copies():
    cur = Cur({"SELECT DISTINCT table_name": [("a",)], "SELECT DISTINCT m.main_table": [("a_std",)],
               "SELECT id FROM _fd.metadata_tables": [(5,), (6,)]})
    assert loading.demo_dataset_ids(cur, "u1") == [5, 6]
    last = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("SELECT id FROM _fd.metadata_tables"))
    assert last == ("u1", ["a", "a_std"])
    assert loading.demo_dataset_ids(Cur(), "u1") == []


def test_the_fair_leftover_check_goes_through_the_kernel_facade(monkeypatch):
    seen = []
    monkeypatch.setattr(loading.kf, "assert_erased", lambda cur, ids: seen.append(list(ids)))
    loading.assert_fair_erased(Cur(), (1, 2))
    assert seen == [[1, 2]]


def test_fair_scores_are_empty_without_the_tables_or_on_error_and_otherwise_read_per_owner(monkeypatch):
    assert loading.fair_scores(DB(Cur(tables=False)), "u1", [1]) == {}
    monkeypatch.setattr(loading.kf, "latest_scores", lambda cur, owner, ids: {1: 87} if owner == "u1" else {})
    assert loading.fair_scores(DB(Cur()), "u1", [1]) == {1: 87}

    def boom(cur, owner, ids):
        raise RuntimeError("db")
    monkeypatch.setattr(loading.kf, "latest_scores", boom)
    db = DB(Cur())
    assert loading.fair_scores(db, "u1", [1]) == {} and db.rollbacks == 1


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
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, story, done))
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 6, "first_table": "t_p1"},
        {"site": "Harbourview Clinic", "role": "main", "table_name": "u", "dataset_id": 7, "first_table": "u_p1"}])
    monkeypatch.setattr(loading, "unit_conversion_dataset", lambda *a: None)
    monkeypatch.setattr(loading, "fair_scores", lambda db, owner, ids: {7: 87})
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = USER, "c@test.com", 9
    return c


def test_the_fair_hook_goes_to_the_first_dataset_that_has_a_standardised_copy(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {7: 99})
    html = client.get("/demo/board").get_data(as_text=True)
    assert html.count('data-guide="fair"') == 1
    hooked = html[html.index('data-guide="fair"') - 80:html.index('data-guide="fair"')]
    assert "/fair/7/describe" in hooked and "/fair/6/describe" in html


def test_without_any_copy_the_fair_hook_goes_to_the_first_dataset(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    html = client.get("/demo/board").get_data(as_text=True)
    hooked = html[html.index('data-guide="fair"') - 80:html.index('data-guide="fair"')]
    assert html.count('data-guide="fair"') == 1 and "/fair/6/describe" in hooked


def test_the_board_shows_the_recorded_score_as_a_self_assessment(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {7: 99})
    html = client.get("/demo/board").get_data(as_text=True)
    assert "(87 of 100, self-assessment)" in html and html.count("self-assessment") == 1


def test_without_the_marker_table_there_are_no_demo_dataset_ids():
    cur = Cur(tables=False, answers={"SELECT DISTINCT table_name": [("a",)], "SELECT id FROM _fd.metadata_tables": [(5,)]})
    assert loading.demo_dataset_ids(cur, "u1") == []
    assert not any(q.startswith("SELECT id FROM _fd.metadata_tables") for q in cur.sql)


def test_datasets_the_drop_skipped_keep_their_fair_rows_and_are_not_checked(monkeypatch, caplog):
    seen = []
    monkeypatch.setattr(loading.kf, "assert_erased", lambda cur, ids: seen.append(list(ids)))
    cur = Cur({"SELECT id, main_table FROM _fd.metadata_tables": [(2, "shared_tbl")]})   # id 2 still has its catalogue row
    with caplog.at_level("WARNING"):
        loading.assert_fair_erased(cur, [1, 2, 3])
    assert seen == [[1, 3]]
    assert any("shared_tbl" in r.getMessage() for r in caplog.records)
    assert not any("u1" in r.getMessage() for r in caplog.records)


def test_a_failing_score_lookup_logs_the_class_and_code_never_the_message_or_a_traceback(monkeypatch, caplog):
    class Boom(Exception):
        pgcode = "42501"
    def bad(cur, owner, ids):
        raise Boom("row (typed-secret) failed")
    monkeypatch.setattr(loading.kf, "latest_scores", bad)
    with caplog.at_level("ERROR"):
        assert loading.fair_scores(DB(Cur()), "u1", [1]) == {}
    text = caplog.text
    assert "Boom" in text and "42501" in text and "typed-secret" not in text and "Traceback" not in text
