"""The demo's side of standardisation: copies of demo data are demo data, the board links to the pages, the guides exist."""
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
    def __init__(self, versions=True, answers=None, fail_on=None):
        self.versions, self.answers, self.fail_on = versions, answers or {}, fail_on
        self.sql, self.params, self.last = [], [], []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.sql.append(s)
        self.params.append(params)
        if self.fail_on and self.fail_on in s:
            raise RuntimeError("boom")
        if s.startswith("SELECT to_regclass"):
            missing = params[0] == "_fd.dataset_versions" and not self.versions
            self.last = [(None,)] if missing else [(params[0],)]
            return
        self.last = next((rows for prefix, rows in self.answers.items() if s.startswith(prefix)), [])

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


ORIGINALS = "SELECT m.table_name FROM _fd.metadata_tables"
COPIES = "SELECT m.table_name FROM _fd.dataset_versions"


def test_standardised_copies_of_other_users_demo_data_are_hidden_by_their_own_flag():
    cur = Cur(answers={ORIGINALS: [("a_p1",)], COPIES: [("a_std_p1",)]})
    assert loading.hidden_provider(cur, "me") == {"a_p1", "a_std_p1"}
    derived = next(s for s in cur.sql if s.startswith(COPIES))
    assert "v.demo_hidden" in derived and "v.owner_id <> %s" in derived and "pipeline_demo_datasets" not in derived


def test_a_failing_copies_lookup_cannot_unhide_the_originals():
    cur = Cur(answers={ORIGINALS: [("a_p1",)]}, fail_on="v.demo_hidden")
    assert loading.hidden_provider(cur, "me") == {"a_p1"}
    assert "SAVEPOINT demo_derived" in cur.sql and "ROLLBACK TO SAVEPOINT demo_derived" in cur.sql


def test_the_copies_are_left_out_when_the_standardise_tables_do_not_exist():
    cur = Cur(versions=False, answers={ORIGINALS: [("a_p1",)]})
    assert loading.hidden_provider(cur, "me") == {"a_p1"}
    assert not any("dataset_versions v" in s for s in cur.sql)


def test_a_users_demo_datasets_to_drop_include_the_standardised_copies_once():
    cur = Cur(answers={"SELECT DISTINCT table_name": [("a",), ("b",)], "SELECT DISTINCT m.main_table": [("a_std",), ("a",)]})
    assert loading.demo_main_tables(cur, "u1") == ["a", "b", "a_std"]
    assert loading.demo_main_tables(Cur(versions=False, answers={"SELECT DISTINCT table_name": [("a",)]}), "u1") == ["a"]


def test_standardised_versions_by_source_dataset():
    cur = Cur(answers={"SELECT v.source_dataset_id, max": [(7, 99), (8, 100)]})
    assert loading.standardised_versions(DB(cur), 9) == {7: 99, 8: 100}
    assert cur.params[-1] == (9,)


def test_standardised_versions_is_empty_without_the_tables_or_on_error():
    assert loading.standardised_versions(DB(Cur(versions=False)), 9) == {}
    db = DB(Cur(fail_on="max(v.dataset_id)"))
    assert loading.standardised_versions(db, 9) == {}
    assert db.rollbacks == 1


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB(Cur()))
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    story = load_stories()["pfas"]
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, story, {"load-data"}))
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 7, "first_table": "t_p1"}])
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = USER, "c@test.com", 9
    return c


def test_the_board_links_each_dataset_to_the_standardise_page(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    html = client.get("/demo/board").get_data(as_text=True)
    assert 'href="/standardise/7/map"' in html and 'data-guide="standardise"' in html
    assert "standardised copy" not in html


def test_the_board_links_to_the_standardised_copy_once_it_exists(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {7: 99})
    html = client.get("/demo/board").get_data(as_text=True)
    assert 'href="/standardise/result/99"' in html and "standardised copy" in html


def test_the_unit_mission_hook_goes_to_the_dataset_that_needs_a_conversion(client, monkeypatch):
    story = load_stories()["pfas"]
    done = {"load-data", "find-identifiers", "map-terms"}
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, story, done))
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 7, "first_table": "t_p1"},
        {"site": "Harbourview Clinic", "role": "main", "table_name": "u", "dataset_id": 8, "first_table": "u_p1"}])
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    asked = []
    monkeypatch.setattr(loading, "unit_conversion_dataset", lambda db, owner, ids: asked.append(list(ids)) or 8)
    html = client.get("/demo/board").get_data(as_text=True)
    assert asked == [[7, 8]] and html.count('data-guide="standardise"') == 1
    assert html.index('data-guide="standardise"') > html.index("/standardise/8/map")


def test_other_missions_point_at_the_first_dataset_without_analysing_anything(client, monkeypatch):
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    monkeypatch.setattr(loading, "unit_conversion_dataset", lambda *a: pytest.fail("not needed for this mission"))
    html = client.get("/demo/board").get_data(as_text=True)
    assert html.count('data-guide="standardise"') == 1 and "/standardise/7/map" in html


def test_a_failing_conversion_lookup_is_none_not_a_500(monkeypatch):
    def boom(cur, owner, ids):
        raise RuntimeError("db")
    monkeypatch.setattr(loading.ks, "rescaling_datasets", boom)
    db = DB(Cur())
    assert loading.unit_conversion_dataset(db, "u1", [1, 2]) is None and db.rollbacks == 1
    monkeypatch.setattr(loading.ks, "rescaling_datasets", lambda cur, owner, ids: [2])
    assert loading.unit_conversion_dataset(db, "u1", [1, 2]) == 2


def test_copies_are_found_through_the_versions_own_main_table():
    cur = Cur(answers={ORIGINALS: [], COPIES: [("a_std_p1",), ("a_std_p2",)]})
    loading.hidden_provider(cur, "me")
    sql = next(s for s in cur.sql if s.startswith(COPIES))
    assert "m.main_table = f.main_table" in sql and "m.id = v.dataset_id" not in sql
    cur = Cur(answers={"SELECT DISTINCT table_name": []})
    loading.demo_main_tables(cur, "u1")
    assert any("m.main_table = f.main_table" in s for s in cur.sql if "dataset_versions" in s)


def test_a_failing_copies_query_stops_the_history_delete_instead_of_leaving_copies_behind():
    cur = Cur(answers={"SELECT DISTINCT table_name": [("a",)]}, fail_on="v.demo_hidden")
    with pytest.raises(loading.DerivedLookupFailed):
        loading.demo_main_tables(cur, "u1")
    with pytest.raises(loading.DerivedLookupFailed):
        loading.drop_user_demo_datasets(Cur(answers={"SELECT DISTINCT table_name": [("a",)]}, fail_on="v.demo_hidden"), "u1")
    assert "ROLLBACK TO SAVEPOINT demo_derived" in cur.sql


def test_the_strict_hidden_provider_raises_when_the_copies_lookup_fails_but_a_missing_table_is_no_copies():
    from src.datasets import hidden
    failing = Cur(answers={ORIGINALS: [("a_p1",)]}, fail_on="v.demo_hidden")
    with pytest.raises(loading.DerivedLookupFailed):
        loading.hidden_provider.fail_closed(failing, "me")
    assert loading.hidden_provider(Cur(answers={ORIGINALS: [("a_p1",)]}, fail_on="v.demo_hidden"), "me") == {"a_p1"}
    assert loading.hidden_provider.fail_closed(Cur(versions=False, answers={ORIGINALS: [("a_p1",)]}), "me") == {"a_p1"}
    # the registry uses it when asked to fail closed, and fails open otherwise
    hidden.clear()
    hidden.register_hidden_tables(loading.hidden_provider)
    try:
        assert hidden.hidden_tables_for(Cur(answers={ORIGINALS: [("a_p1",)]}, fail_on="v.demo_hidden"), "me") == {"a_p1"}
        with pytest.raises(hidden.HiddenLookupError):
            hidden.hidden_tables_for(Cur(answers={ORIGINALS: [("a_p1",)]}, fail_on="v.demo_hidden"), "me", fail_closed=True)
    finally:
        hidden.clear()
        hidden.register_hidden_tables(loading.hidden_provider)
