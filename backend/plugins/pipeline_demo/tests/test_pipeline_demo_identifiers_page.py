"""The identifiers page of a loaded dataset: owner- and session-checked, names and kinds only."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from kernel import trace
from plugins.pipeline_demo import loading, routes as demo_routes
from plugins.pipeline_demo.story import load_stories
from src.auth import decorators

USER = str(uuid.uuid4())


class Cur:
    description = []

    def __init__(self): self.last = []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT table_name FROM _fd.pipeline_demo_datasets"):
            self.last = [("d_aaaaaaaa",)] if tuple(params) == (9, 7, USER) else []
        elif s.startswith("SELECT table_name FROM _fd.metadata_tables WHERE main_table"):
            self.last = [("d_aaaaaaaa_p1",)]
        elif "FROM information_schema.columns" in s:
            self.last = [("patient_nr",), ("full_name",), ("postcode",), ("score",)]
        elif s.startswith('SELECT "patient_nr"'):
            self.last = [("h1", "Anna Aldermoor", "1234 AB", "3"), ("h2", "Bram Dunmere", "1234 AC", "4")]
        else:
            self.last = []

    def fetchall(self): return list(self.last)
    def fetchone(self): return self.last[0] if self.last else None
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
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    story = load_stories()["pfas"]
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, story, set()))
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = USER, "c@test.com", 9
    return c


def test_shows_column_names_and_kinds_but_never_values(client):
    html = client.get("/demo/datasets/7/identifiers").get_data(as_text=True)
    assert "full_name" in html and "direct" in html and "postcode" in html and "quasi" in html
    for value in ("Anna", "Aldermoor", "1234 AB", ">h1<"):   # ">h1<": a table cell value, not the <h1> tag
        assert value not in html


def test_a_dataset_that_is_not_in_the_open_session_is_a_404(client):
    assert client.get("/demo/datasets/8/identifiers").status_code == 404
    assert client.post("/demo/datasets/8/identifiers", data={"reviewed": "on"}).status_code == 404


def test_confirming_emits_the_event_with_counts_only(client):
    seen = []
    trace.add_listener(seen.append)
    try:
        r = client.post("/demo/datasets/7/identifiers", data={"reviewed": "on"})
    finally:
        trace.remove_listener(seen.append)
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/board")
    ev = [e for e in seen if e.event == "intake.identifiers_reviewed"]
    assert len(ev) == 1 and ev[0].technical == {"dataset_id": 7, "direct": 2, "quasi": 1, "special": 0}
    assert "full_name" not in ev[0].plain


def test_confirming_needs_the_checkbox(client):
    assert client.post("/demo/datasets/7/identifiers", data={}).status_code == 400


def test_other_users_cannot_open_it(client):
    with client.session_transaction() as s:
        s["user"] = str(uuid.uuid4())
    assert client.get("/demo/datasets/7/identifiers").status_code == 404


def test_the_confirm_button_has_its_guide_hook(client):
    assert 'data-guide="confirm-identifiers"' in client.get("/demo/datasets/7/identifiers").get_data(as_text=True)


def test_the_marker_lookup_checks_session_and_owner(client):
    # the stub answers only for (session 9, dataset 7, this user); the session id comes from the
    # server-side session, never from the request
    assert client.get("/demo/datasets/7/identifiers?session_id=1&session=1").status_code == 200
    assert client.post("/demo/datasets/7/identifiers", data={"reviewed": "on", "session_id": "1"}).status_code == 302


def test_a_database_error_looking_up_the_dataset_is_a_flash_not_a_500(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(loading, "dataset_in_session", boom)
    r = client.get("/demo/datasets/7/identifiers")
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/board")


def test_the_page_has_a_real_required_checkbox_and_no_hidden_reviewed(client):
    html = client.get("/demo/datasets/7/identifiers").get_data(as_text=True)
    assert 'type="checkbox"' in html and 'name="reviewed"' in html and "required" in html
    assert 'type="hidden" name="reviewed"' not in html


def test_the_event_is_emitted_only_the_first_time(client, monkeypatch):
    seen = []
    trace.add_listener(seen.append)
    monkeypatch.setattr(loading, "identifiers_already_reviewed", lambda cur, sid, did: True)
    try:
        r = client.post("/demo/datasets/7/identifiers", data={"reviewed": "on"})
    finally:
        trace.remove_listener(seen.append)
    assert r.status_code == 302
    assert [e for e in seen if e.event == "intake.identifiers_reviewed"] == []
