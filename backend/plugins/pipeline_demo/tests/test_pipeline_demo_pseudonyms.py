"""Act 1 side mission: the drawer shows one patient number before and after pseudonymisation (no database)."""
import hashlib
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from kernel import trace
from plugins.pipeline_demo import loading, routes as demo_routes
from plugins.pipeline_demo.catalogue import check_technical
from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.story import load_stories, mission_matches
from src.auth import decorators
from src.privacy import pseudonym

USER = str(uuid.uuid4())
KEY = "k" * 16 + "0123456789abcdef"
SITE = "St. Elara Hospital"


@pytest.fixture(autouse=True)
def _files(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    generate.materialise("pfas_consortium")
    monkeypatch.delenv(pseudonym.ENV_NAME, raising=False)


def first_patient():
    from kernel import datasets as kd
    path = next(p for ref, p in generate.site_files("pfas_consortium") if ref.name == SITE)
    return kd.read_table(path)[1][0][0]


class Cur:
    def __init__(self, stored=None, viewed=False):
        self.stored, self.viewed, self.sql, self.params, self.rows = stored, viewed, [], [], []
    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text); self.params.append(params)
        if text.startswith("SELECT 1 FROM _fd.pipeline_demo_events"):
            self.rows = [(1,)] if self.viewed else []
        elif text.startswith("SELECT t."):
            self.rows = [(self.stored,)] if self.stored else []
    def fetchone(self): return self.rows[0] if self.rows else None
    def __enter__(self): return self
    def __exit__(self, *a): return False


DATASET = {"site": SITE, "role": "main", "table_name": "t", "dataset_id": 7, "first_table": "t_p1"}
STORY = load_stories()["pfas"]


def test_a_plain_hash_is_named_as_such():
    stored = hashlib.sha256(first_patient().encode()).hexdigest()
    found = loading.pseudonym_example(Cur(stored), USER, STORY, DATASET)
    assert found == (7, "SHA-256", first_patient(), stored)


def test_a_keyed_hash_is_named_as_such(monkeypatch):
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    stored = pseudonym.pseudonymise(first_patient())
    found = loading.pseudonym_example(Cur(stored), USER, STORY, DATASET)
    assert found[1] == "HMAC-SHA256" and found[3] == stored and found[3] != hashlib.sha256(first_patient().encode()).hexdigest()


def test_a_table_written_under_another_key_shows_nothing(monkeypatch):
    monkeypatch.setenv(pseudonym.ENV_NAME, "z" * 20 + "abcdefghijkl")
    other = pseudonym.pseudonymise(first_patient())
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    assert loading.pseudonym_example(Cur(other), USER, STORY, DATASET) is None
    assert loading.pseudonym_example(Cur(None), USER, STORY, DATASET) is None


def test_the_query_is_limited_to_the_owners_own_table_and_validated():
    cur = Cur(hashlib.sha256(first_patient().encode()).hexdigest())
    loading.pseudonym_example(cur, USER, STORY, DATASET)
    assert cur.params[-1] == ("t_p1", USER) and "m.owner_id = %s" in cur.sql[-1]
    assert loading.pseudonym_example(cur, USER, STORY, dict(DATASET, first_table='t"; DROP')) is None
    assert loading.pseudonym_example(cur, USER, STORY, dict(DATASET, site="Nowhere")) is None


@pytest.fixture
def client(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)

    class DB:
        def cursor(self): return Cur()
        def commit(self): pass
        def rollback(self): pass
        def close(self): pass
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(demo_routes, "_session_context", lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, STORY, set()))
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [DATASET])
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = USER, "c@test.com", 9
    return c


def post(client, monkeypatch, found, viewed=False):
    seen = []
    trace.add_listener(seen.append)
    monkeypatch.setattr(loading, "pseudonyms_already_viewed", lambda cur, sid: viewed)
    monkeypatch.setattr(loading, "pseudonym_example", lambda cur, owner, story, d: found)
    try:
        r = client.post("/demo/api/pseudonyms/viewed")
    finally:
        trace.remove_listener(seen.append)
    return r, seen


def test_opening_the_drawer_records_one_event_with_the_example_in_its_data_fields_only(client, monkeypatch):
    r, seen = post(client, monkeypatch, (7, "HMAC-SHA256", "SE-00001", "a" * 64))
    assert r.get_json() == {"emitted": True} and "SE-00001" not in r.get_data(as_text=True)
    ev = seen[0]
    assert ev.event == "intake.pseudonyms_viewed" and set(ev.data_fields) == {"example_before", "example_after"}
    assert check_technical(ev.event, ev.technical) == [] and ev.without_data() == {"dataset_id": 7, "algorithm": "HMAC-SHA256"}
    assert "SE-00001" not in ev.plain and "a" * 64 not in ev.plain
    assert mission_matches(STORY.mission("hashed-ids"), ev.event, ev.technical)


def test_a_plain_hash_says_so_in_the_sentence_and_still_completes_the_mission(client, monkeypatch):
    r, seen = post(client, monkeypatch, (7, "SHA-256", "SE-00001", "b" * 64))
    assert "plain hash" in seen[0].plain and "FAIRDB_PSEUDONYM_KEY" in seen[0].plain
    assert mission_matches(STORY.mission("hashed-ids"), seen[0].event, seen[0].technical)


def test_nothing_is_recorded_twice_or_when_there_is_no_example(client, monkeypatch):
    assert post(client, monkeypatch, (7, "SHA-256", "x", "y"), viewed=True)[1] == []
    r, seen = post(client, monkeypatch, None)
    assert r.get_json() == {"emitted": False} and seen == []


def test_anonymous_callers_are_sent_away_and_the_csrf_token_is_required(client):
    assert client.application.test_client().post("/demo/api/pseudonyms/viewed").status_code == 302
    client.application.config["CSRF_ENABLED"] = True
    assert client.post("/demo/api/pseudonyms/viewed").status_code == 400


def test_a_database_error_gives_a_plain_no_and_logs_only_the_class(client, monkeypatch, caplog):
    def boom(cur, owner, story, d):
        raise RuntimeError("secret detail SE-00001")
    monkeypatch.setattr(loading, "pseudonyms_already_viewed", lambda cur, sid: False)
    monkeypatch.setattr(loading, "pseudonym_example", boom)
    r = client.post("/demo/api/pseudonyms/viewed")
    assert r.status_code == 200 and r.get_json() == {"emitted": False}
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text and "SE-00001" not in caplog.text


def test_the_overlay_asks_once_when_the_drawer_opens_and_ignores_failures():
    from flask import render_template, session
    app = app_module.create_app()
    with app.test_request_context("/dashboard/"):
        session["demo_session_id"] = 1
        html = render_template("pipeline_demo/_overlay.html")
    assert '/demo/api/pseudonyms/viewed", { method: "POST"' in html and "if (open) askPseudonyms();" in html
    assert "pseudonymsAsked" in html and "innerHTML" not in html


def test_the_hashed_ids_mission_keeps_its_drawer_guide_and_says_what_the_hash_is():
    m = STORY.mission("hashed-ids")
    assert [g.target for g in m.guide] == ["#pd-drawer-btn"]
    assert any("keyed" in h or "secret key" in h for h in m.hints)
