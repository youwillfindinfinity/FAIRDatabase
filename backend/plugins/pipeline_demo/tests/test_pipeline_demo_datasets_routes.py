"""The dataset routes: roles, CSRF, ownership of the session, paths (no database)."""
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


class DB:
    def cursor(self): raise AssertionError("no queries expected")
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"], s["demo_session_id"] = USER, "c@test.com", 9
    return c


def in_session(monkeypatch, slug="pfas"):
    story = load_stories()[slug]
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": slug}, story, set()))
    return story


def test_load_calls_the_loader_for_main_and_party(client, monkeypatch):
    in_session(monkeypatch)
    calls = []
    monkeypatch.setattr(loading, "load_sites", lambda db, sid, owner, story, roles: calls.append(roles) or [("site", "made")])
    r = client.post("/demo/datasets/load")
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/board")
    assert calls == [("main", "party")]


def test_load_without_a_session_goes_to_the_start_page(client, monkeypatch):
    monkeypatch.setattr(demo_routes, "_session_context", lambda: None)
    r = client.post("/demo/datasets/load")
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/")


def test_story_without_ready_made_data_is_a_400(client, monkeypatch):
    story = in_session(monkeypatch)
    monkeypatch.setattr(demo_routes.datasets_generate, "GENERATORS", {})
    assert client.post("/demo/datasets/load").status_code == 400


def test_add_site_needs_the_data_loaded_first(client, monkeypatch):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    monkeypatch.setattr(loading, "load_sites", lambda *a, **k: pytest.fail("must not load"))
    assert client.post("/demo/datasets/add-site").status_code == 302


def test_add_site_loads_the_held_back_site(client, monkeypatch):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [{"role": "main"}])
    calls = []
    monkeypatch.setattr(loading, "load_sites", lambda db, sid, owner, story, roles: calls.append(roles) or [("site", "made")])
    client.post("/demo/datasets/add-site")
    assert calls == [("held_back",)]


@pytest.mark.parametrize("rel", ["../x.csv", "/etc/passwd", "pfas_consortium/nope.csv", "", "diabetes_registry/x.csv"])
def test_use_example_refuses_other_paths(client, monkeypatch, rel):
    in_session(monkeypatch)
    assert client.post("/demo/datasets/use-example", data={"example": rel}).status_code == 400


def test_use_example_loads_one_site(client, monkeypatch):
    in_session(monkeypatch)
    rel = "pfas_consortium/st_elara_hospital.csv"
    generate.materialise("pfas_consortium")
    seen = []
    monkeypatch.setattr(loading, "load_site_file", lambda db, sid, owner, story, site, path: seen.append(site.name) or True)
    assert client.post("/demo/datasets/use-example", data={"example": rel}).status_code == 302
    assert seen == ["St. Elara Hospital"]


def test_anonymous_cannot_post(client):
    anon = client.application.test_client()
    assert anon.post("/demo/datasets/load").status_code == 302


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_admin_curator_and_tester_may_load(client, monkeypatch, role):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "load_sites", lambda *a, **k: [])
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    assert client.post("/demo/datasets/load").status_code == 302


@pytest.mark.parametrize("path", ["/demo/datasets/load", "/demo/datasets/add-site", "/demo/datasets/use-example"])
def test_a_visualizer_is_told_to_start_a_story_first(client, monkeypatch, path):
    in_session(monkeypatch)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "visualizer")
    r = client.post(path, data={"example": "x"})
    assert r.status_code == 403
    assert "Start a story first; that gives you tester rights" in r.get_data(as_text=True)


@pytest.mark.parametrize("path", ["/demo/datasets/load", "/demo/datasets/add-site", "/demo/datasets/use-example"])
def test_an_accessor_cannot_change_data(client, monkeypatch, path):
    in_session(monkeypatch)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "accessor")
    r = client.post(path, data={"example": "x"})
    assert r.status_code == 403
    assert "The accessor role cannot change data; use a curator or tester account" in r.get_data(as_text=True)


def test_a_very_long_example_path_is_a_400_not_a_crash(client, monkeypatch):
    in_session(monkeypatch)
    r = client.post("/demo/datasets/use-example", data={"example": "pfas_consortium/" + "a" * 5000 + ".csv"})
    assert r.status_code == 400


class LCur:
    description = []

    def execute(self, sql, *a, **k): self.regclass = "to_regclass" in sql
    def fetchall(self): return []
    def fetchone(self): return ("_fd.pipeline_demo_datasets",) if getattr(self, "regclass", False) else None
    def __enter__(self): return self
    def __exit__(self, *a): return False


class LoadDB:
    def cursor(self): return LCur()
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


def _emit_loaded():
    from kernel import trace
    trace.emit("intake.dataset_loaded", plain="x", technical={"dataset_id": 1, "rows": 1, "columns": 2},
               pillar="intake")


def test_a_failing_load_records_no_event(client, monkeypatch):
    in_session(monkeypatch)
    from plugins.pipeline_demo import recorder
    recorded = []
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: LoadDB())
    monkeypatch.setattr(recorder, "record_events", lambda db, sid, owner, events: recorded.append(events) or [])

    def emit_then_fail(*a, **k):
        _emit_loaded()
        raise RuntimeError("db")

    monkeypatch.setattr(loading.kd, "create_owned_dataset", emit_then_fail)
    r = client.post("/demo/datasets/load")
    assert r.status_code == 302 and recorded == []


def test_a_successful_load_records_its_event(client, monkeypatch):
    in_session(monkeypatch)
    from plugins.pipeline_demo import recorder
    recorded = []
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: LoadDB())
    monkeypatch.setattr(recorder, "record_events", lambda db, sid, owner, events: recorded.append(events) or [])

    def emit_and_create(cur, **k):
        _emit_loaded()
        return loading.kd.CreatedDataset(dataset_id=1, table_name="t1", chunk_tables=["t1_p1"])

    monkeypatch.setattr(loading.kd, "create_owned_dataset", emit_and_create)
    assert client.post("/demo/datasets/load").status_code == 302
    assert len(recorded) == 1 and len(recorded[0]) == 3          # one event per loaded site


def test_the_board_offers_the_load_button_and_the_identifiers_link(client, monkeypatch):
    story = in_session(monkeypatch)
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    html = client.get("/demo/board").get_data(as_text=True)
    assert "Load the data" in html and "color:#111" in html
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, story, {"load-data"}))
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 7, "first_table": "t_p1"}])
    html = client.get("/demo/board").get_data(as_text=True)
    assert "/demo/datasets/7/identifiers" in html and "Add another site" in html


@pytest.mark.parametrize("path", ["/demo/datasets/load", "/demo/datasets/add-site"])
@pytest.mark.parametrize("exc", [loading.LoadError("The demo files could not be written: disk full"),
                                 ValueError("bad"), OSError("disk")])
def test_a_load_error_is_a_plain_message_not_a_500(client, monkeypatch, path, exc):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [{"role": "main"}])

    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(loading, "load_sites", boom)
    r = client.post(path)
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/board")
    with client.session_transaction() as s:
        flashed = [m for _, m in s.get("_flashes", [])]
    assert flashed and "Traceback" not in flashed[0]
    assert "disk full" not in flashed[0]            # details go to the log, not to the page


def test_use_example_load_error_is_a_plain_message(client, monkeypatch):
    in_session(monkeypatch)
    generate.materialise("pfas_consortium")
    def boom(*a, **k):
        raise loading.LoadError("The demo file for St. Elara Hospital could not be read: x")
    monkeypatch.setattr(loading, "load_site_file", boom)
    r = client.post("/demo/datasets/use-example", data={"example": "pfas_consortium/st_elara_hospital.csv"})
    assert r.status_code == 302


def test_the_board_says_the_data_is_synthetic(client, monkeypatch):
    story = in_session(monkeypatch)
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 7, "first_table": "t_p1"}])
    html = client.get("/demo/board").get_data(as_text=True)
    assert "Synthetic data" in html


def test_the_loaded_description_says_synthetic():
    import inspect
    assert "Synthetic demo data" in inspect.getsource(loading._load_one)


def test_the_panel_has_the_guide_hooks(client, monkeypatch):
    story = in_session(monkeypatch)
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    assert 'data-guide="load-data"' in client.get("/demo/board").get_data(as_text=True)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "St. Elara Hospital", "role": "main", "table_name": "t", "dataset_id": 7, "first_table": "t_p1"}])
    html = client.get("/demo/board").get_data(as_text=True)
    assert 'data-guide="review-identifiers"' in html and 'data-guide="add-site"' in html


NOT_PREPARED = "The demo files could not be prepared on this server; ask an admin."
NOT_SET_UP = "Demo data loading is not set up on this database yet; ask an admin."


def _flashes(client):
    with client.session_transaction() as s:
        return [m for _, m in s.get("_flashes", [])]


def test_board_survives_files_that_cannot_be_prepared(client, monkeypatch):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])

    def boom(key):
        raise generate.MaterialiseError("cannot write /srv/secret/path")

    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", boom)
    r = client.get("/demo/board")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and NOT_PREPARED in html and "/srv/secret" not in html


def test_board_survives_an_oserror_too(client, monkeypatch):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised",
                        lambda key: (_ for _ in ()).throw(OSError("denied")))
    assert client.get("/demo/board").status_code == 200


@pytest.mark.parametrize("path", ["/demo/datasets/load", "/demo/datasets/add-site"])
def test_a_missing_marker_table_gives_a_plain_message(client, monkeypatch, path):
    in_session(monkeypatch)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [{"role": "main"}])
    monkeypatch.setattr(loading, "load_sites", lambda *a, **k: (_ for _ in ()).throw(loading.NotSetUp(NOT_SET_UP)))
    r = client.post(path)
    assert r.status_code == 302 and _flashes(client) == [NOT_SET_UP]


def test_use_example_with_unpreparable_files_is_not_an_unknown_file(client, monkeypatch):
    in_session(monkeypatch)
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised",
                        lambda key: (_ for _ in ()).throw(generate.MaterialiseError("no space /srv/x")))
    r = client.post("/demo/datasets/use-example", data={"example": "pfas_consortium/st_elara_hospital.csv"})
    assert r.status_code == 302
    flashed = _flashes(client)
    assert flashed == [NOT_PREPARED]


@pytest.mark.parametrize("mode, guest, shows_paths", [("local", False, True), ("hosted", False, False),
                                                      ("local", True, False)])
def test_full_paths_only_in_local_mode(client, monkeypatch, tmp_path, mode, guest, shows_paths):
    in_session(monkeypatch)
    monkeypatch.setenv("FAIRDB_DEMO_MODE", mode)
    monkeypatch.setattr(demo_routes.guests, "is_guest_account", lambda: guest)
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    html = client.get("/demo/board").get_data(as_text=True)
    assert "st_elara_hospital.csv" in html
    assert (str(tmp_path) in html) is shows_paths
