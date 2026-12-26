"""Tracks (design section 4.4): one story line per module, and the run-through assembled from them (no database)."""
import html as htmllib
import os
import re
import secrets
import shutil
import uuid

import pytest
import yaml

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from kernel import trace
from plugins.pipeline_demo import loading, prepare, recorder, routes as demo_routes
from plugins.pipeline_demo.catalogue import check_technical
from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.progress import newly_completed
from plugins.pipeline_demo.story import STORIES_DIR, StoryError, load_stories, load_story, reload_stories
from src.auth import decorators

USER = str(uuid.uuid4())
TRACKS = ["intake", "standardisation", "fair", "gdpr", "fl", "passport"]
STARTS = {"intake": "none", "standardisation": "loaded", "fair": "standardised", "gdpr": "standardised",
          "fl": "standardised", "passport": "none"}
SITES = ["St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic"]


# ---- the files ----------------------------------------------------------------------------------

def test_the_run_through_is_assembled_from_the_tracks_in_order():
    stories = load_stories()
    pfas = stories["pfas"]
    assert [a.slug for a in pfas.acts] == ["intake", "standardisation", "fair", "gdpr", "fl", "finale"]
    assert pfas.tracks == tuple(f"pfas-{t}" for t in TRACKS)
    assert pfas.track is None and pfas.world == "pfas" and pfas.starts_from == "none"


def test_each_track_is_a_story_of_its_own_with_one_act():
    stories = load_stories()
    pfas = stories["pfas"]
    for i, name in enumerate(TRACKS):
        s = stories[f"pfas-{name}"]
        assert s.world == "pfas" and s.track == name and s.dataset == pfas.dataset
        assert s.world_title == pfas.title and s.premise == pfas.premise
        assert s.acts == (pfas.acts[i],)                       # the same missions, written once
        assert s.starts_from == STARTS[name]
        assert s.available is (name != "passport")
        sentences = [x for x in s.setup.replace("\n", " ").split(". ") if x.strip()]
        assert 2 <= len(sentences) <= 3, (name, s.setup)
        assert "Act " not in s.setup and re.search(r"\byour?\b", s.setup.lower())


def test_no_mission_text_refers_to_an_act_by_number():
    for m in load_stories()["pfas"].missions():
        text = " ".join([m.briefing, *m.hints, *(g.say for g in m.guide)])
        assert not any(f"Act {n}" in text for n in range(1, 7)), m.slug
        assert "dataset you standardised" not in text, m.slug


def _copy(tmp_path):
    shutil.copy(STORIES_DIR / "pfas.yaml", tmp_path / "pfas.yaml")
    shutil.copytree(STORIES_DIR / "pfas", tmp_path / "pfas")
    return tmp_path


def _edit(path, fn):
    d = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(d)
    path.write_text(yaml.safe_dump(d), encoding="utf-8")


@pytest.mark.parametrize("change, message", [
    (lambda root: _edit(root / "pfas" / "fair.yaml", lambda d: d.update(starts_from="mapped")), r"fair\.yaml.*starts_from"),
    (lambda root: _edit(root / "pfas" / "fair.yaml", lambda d: d.pop("setup")), r"fair\.yaml.*setup"),
    (lambda root: _edit(root / "pfas" / "fair.yaml", lambda d: d.update(track="gdpr")), r"fair\.yaml.*track"),
    (lambda root: _edit(root / "pfas" / "fair.yaml", lambda d: d.update(available="no")), r"fair\.yaml.*available"),
    (lambda root: _edit(root / "pfas.yaml", lambda d: d["tracks"].append("magic")), r"pfas\.yaml.*unknown track 'magic'"),
    (lambda root: _edit(root / "pfas.yaml", lambda d: d["tracks"].remove("fl")), r"fl\.yaml.*unknown track"),
    (lambda root: _edit(root / "pfas.yaml", lambda d: d["tracks"].append("fl")), r"pfas\.yaml.*twice"),
    (lambda root: _edit(root / "pfas" / "fair.yaml",
                        lambda d: d["act"]["missions"][0].update(slug="load-data")),
     r"fair\.yaml.*duplicate mission slug 'load-data'"),
    (lambda root: _edit(root / "pfas" / "fair.yaml", lambda d: d["act"]["missions"][0].pop("briefing")),
     r"fair\.yaml.*act 'fair'.*mission 'describe'.*briefing"),
])
def test_a_broken_track_is_refused_naming_the_file(tmp_path, change, message):
    root = _copy(tmp_path)
    change(root)
    with pytest.raises(StoryError, match=message):
        load_story(root / "pfas.yaml")


# ---- prepared events ----------------------------------------------------------------------------

def test_a_prepared_event_never_completes_a_mission():
    story = load_stories()["pfas-intake"]
    tech = {"dataset_id": 1, "rows": 10, "columns": 3}
    assert newly_completed(story, set(), "intake.dataset_loaded", tech, "local") == ["load-data"]
    assert newly_completed(story, set(), "intake.dataset_loaded", dict(tech, prepared=True), "local") == []


def test_the_catalogue_accepts_the_prepared_flag_on_any_event():
    tech = {"dataset_id": 1, "mapped_columns": 2, "unmapped_columns": 0, "prepared": True}
    assert check_technical("standardise.mapping_saved", tech) == []
    assert check_technical("standardise.mapping_saved", dict(tech, prepared="yes"))


def test_events_of_a_preparation_are_marked_and_those_of_a_failed_step_can_be_dropped():
    app = app_module.create_app()
    trace.add_listener(recorder.on_trace)
    with app.test_request_context():
        from flask import g, session
        session["demo_session_id"] = 1
        trace.emit("intake.dataset_loaded", plain="a", technical={"rows": 1})
        with recorder.preparing():
            trace.emit("intake.dataset_loaded", plain="b", technical={"rows": 1})
            mark = recorder.event_mark()
            trace.emit("standardise.mapping_saved", plain="c", technical={})
            recorder.discard_events(since=mark)
        trace.emit("intake.dataset_loaded", plain="d", technical={"rows": 1})
        buf = getattr(g, recorder._BUFFER)
    assert [(e.plain, e.technical.get("prepared", False)) for e in buf] == [("a", False), ("b", True), ("d", False)]


# ---- preparing a session ------------------------------------------------------------------------

class Cur:
    def __init__(self, db): self.db = db
    def execute(self, sql, params=()): self.db.sql.append((sql, params))
    def fetchone(self): return None
    def fetchall(self): return []
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self): self.sql, self.commits, self.rollbacks = [], 0, 0
    def cursor(self, **kw): return Cur(self)
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1
    def close(self): pass


def _rows(sites=SITES, start=1):
    return [{"site": n, "role": "main", "table_name": f"t{i}", "dataset_id": i, "first_table": f"t{i}_p1"}
            for i, n in enumerate(sites, start)]


@pytest.fixture
def prep(monkeypatch):
    calls = {"load": [], "standardise": [], "link": []}
    monkeypatch.setattr(loading, "load_sites", lambda db, sid, owner, story, roles: calls["load"].append(roles))
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: _rows())
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    monkeypatch.setattr(loading, "reusable_datasets", lambda db, owner, story, usable=None: {})
    monkeypatch.setattr(loading, "link_datasets", lambda db, sid, owner, rows: calls["link"].append(rows))
    monkeypatch.setattr(prepare.ks, "standardise_defaults", lambda cur, owner, did: calls["standardise"].append(did) or 100 + did)
    return calls


def run_prepare(slug, keep=False):
    app = app_module.create_app()
    with app.test_request_context():
        return prepare.prepare(DB(), 9, USER, load_stories()[slug], keep)


@pytest.mark.parametrize("slug, load, std", [
    ("pfas", [], []), ("pfas-intake", [], []),
    ("pfas-standardisation", [("main", "party")], []),
    ("pfas-fair", [("main", "party")], [1, 2, 3]),
    ("pfas-gdpr", [("main", "party")], [1, 2, 3]),
    ("pfas-fl", [("main", "party")], [1, 2, 3]),
])
def test_prepare_brings_the_data_to_where_the_track_starts(prep, slug, load, std):
    messages = run_prepare(slug)
    assert prep["load"] == load and prep["standardise"] == std and not prep["link"]
    assert bool(messages) == bool(load)
    if std:
        assert "missing" in messages[0][1]                      # the choices made for the user are said


def test_continuing_links_the_earlier_datasets_and_copies_nothing(prep, monkeypatch):
    monkeypatch.setattr(loading, "reusable_datasets", lambda db, owner, story, usable=None: {"standardised": _rows()})
    messages = run_prepare("pfas-gdpr", keep=True)
    assert prep["link"] == [_rows()] and prep["load"] == [] and prep["standardise"] == []
    assert messages == [("info", "Your datasets from an earlier session are ready to use.")]


def test_continuing_with_nothing_to_continue_prepares_fresh_data(prep):
    run_prepare("pfas-standardisation", keep=True)
    assert prep["load"] == [("main", "party")] and not prep["link"]


def test_a_failed_standardisation_keeps_what_was_loaded_and_shows_no_detail(prep, monkeypatch, caplog):
    def std(cur, owner, did):
        if did == 2:
            trace.emit("standardise.mapping_saved", plain="half", technical={})
            raise RuntimeError("/srv/secret/path")
        prep["standardise"].append(did)
    monkeypatch.setattr(prepare.ks, "standardise_defaults", std)
    messages = run_prepare("pfas-fair")
    assert prep["standardise"] == [1]
    assert messages == [("warning", prepare.PREPARE_FAILED)]
    assert "/srv/" not in messages[0][1]


def test_a_failed_load_is_a_plain_message(prep, monkeypatch):
    monkeypatch.setattr(loading, "load_sites", lambda *a: (_ for _ in ()).throw(loading.LoadError("/srv/x unreadable")))
    assert run_prepare("pfas-fair") == [("warning", prepare.PREPARE_FAILED)]


def test_reusable_datasets_picks_the_newest_copy_of_every_main_site(monkeypatch):
    markers = [("St. Elara Hospital", "main", 11, "t11"), ("Ridgeway Medical Centre", "main", 12, "t12"),
               ("Harbourview Clinic", "main", 13, "t13"), ("St. Elara Hospital", "main", 1, "t1"),
               ("Northgate Hospital", "held_back", 14, "t14"), ("Ridgeway Medical Centre", "main", 2, "t2"),
               ("Harbourview Clinic", "main", 3, "t3")]

    class C(Cur):
        def fetchall(self):
            sql = self.db.sql[-1][0]
            if "pipeline_demo_datasets" in sql:
                return markers
            if "dataset_versions" in sql:
                return [(1,), (12,), (13,)]
            return []

        def fetchone(self):
            return (True,)

    db = DB()
    db.cursor = lambda **kw: C(db)
    found = loading.reusable_datasets(db, USER, load_stories()["pfas-gdpr"])
    assert [r["dataset_id"] for r in found["loaded"]] == [11, 2, 3]       # the newest without a copy
    assert [r["dataset_id"] for r in found["standardised"]] == [1, 12, 13]     # the newest one that has a copy
    sql, params = next(s for s in db.sql if "pipeline_demo_datasets d" in s[0])
    assert params[0] == USER and set(params[1]) == {"pfas", *(f"pfas-{t}" for t in TRACKS)}


def test_linking_inserts_marker_rows_only():
    db = DB()
    loading.link_datasets(db, 9, USER, _rows())
    inserts = [p for s, p in db.sql if s.startswith("INSERT INTO _fd.pipeline_demo_datasets")]
    assert [p[:3] for p in inserts] == [(9, 1, "t1"), (9, 2, "t2"), (9, 3, "t3")] and db.commits == 1


def test_dataset_names_use_the_world_not_the_track(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    names = []

    class Made:
        dataset_id, table_name = 1, "x"
    monkeypatch.setattr(loading.kd, "create_owned_dataset", lambda cur, **kw: names.append((kw["name"], kw["description"])) or Made())
    ref, path = generate.site_files("pfas_consortium")[0]
    generate.materialise("pfas_consortium")
    loading._load_one(Cur(DB()), 9, USER, load_stories()["pfas-fair"], ref, path)
    assert names == [(f"pfas {ref.name}", f"Synthetic demo data: {ref.name} (Three Rivers PFAS Consortium). No real people.")]


# ---- the pages ----------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False, WTF_CSRF_ENABLED=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(recorder, "latest_progress", lambda db, owner: {"pfas-intake": {"load-data"}})
    monkeypatch.setattr(loading, "reusable_datasets", lambda db, owner, story, usable=None: {"loaded": _rows()} if story.world else {})
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    return c


def test_the_menu_shows_six_tracks_and_the_run_through(client):
    html = client.get("/demo/stories").get_data(as_text=True)
    stories = load_stories()
    for name in TRACKS:
        s = stories[f"pfas-{name}"]
        card = html.split(f'id="pd-track-{s.slug}"', 1)[1].split("</li>", 1)[0]
        assert s.title in card
        if s.available:
            assert f'value="{s.slug}"' in card and "missions done" in card
        else:
            assert "Coming soon" in card and "<button" not in card
    intake = html.split('id="pd-track-pfas-intake"', 1)[1].split("</li>", 1)[0]
    assert "1 of 3 missions done" in intake and "2 min" in intake and "Continue with my data" not in intake
    std = html.split('id="pd-track-pfas-standardisation"', 1)[1].split("</li>", 1)[0]
    assert "Continue with my data" in std and "Start with fresh data" in std and "0 of 3 missions done" in std
    assert 'value="keep"' in std and 'value="fresh"' in std
    fair = html.split('id="pd-track-pfas-fair"', 1)[1].split("</li>", 1)[0]
    assert "Continue with my data" not in fair and ">Start<" in fair       # nothing standardised yet
    assert 'value="pfas"' in html and "Full run-through" in html


def test_the_menu_loads_when_progress_cannot_be_read(client, monkeypatch):
    def boom(*a):
        raise RuntimeError("no table")
    monkeypatch.setattr(recorder, "latest_progress", boom)
    monkeypatch.setattr(loading, "reusable_datasets", boom)
    assert client.get("/demo/stories").status_code == 200


def test_the_anonymous_page_has_the_cards_without_start_buttons(client):
    anon = client.application.test_client()
    html = anon.get("/demo/").get_data(as_text=True)
    assert 'id="pd-track-pfas-fair"' in html and 'name="story"' not in html


def test_starting_a_track_prepares_after_the_session_exists(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(recorder, "start_session", lambda db, owner, slug, mode, commit=True: 9)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)

    def fake(db, sid, owner, story, keep):
        from flask import session
        seen.update(sid=sid, slug=story.slug, keep=keep, in_session=session.get("demo_session_id"))
        return [("info", "ready")]
    monkeypatch.setattr(demo_routes.prepare_data, "prepare", fake)
    r = client.post("/demo/sessions", data={"story": "pfas-gdpr", "data": "keep"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/board")
    assert seen == {"sid": 9, "slug": "pfas-gdpr", "keep": True, "in_session": 9}
    with client.session_transaction() as s:
        assert ("info", "ready") in s["_flashes"]


def test_an_unavailable_track_cannot_be_started(client, monkeypatch):
    monkeypatch.setattr(recorder, "start_session", lambda *a, **k: pytest.fail("must not start"))
    assert client.post("/demo/sessions", data={"story": "pfas-passport"}).status_code == 400


def test_the_accessor_role_gets_no_prepared_data(client, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "accessor")
    monkeypatch.setattr(recorder, "start_session", lambda *a, **k: 9)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(demo_routes.prepare_data, "prepare", lambda *a, **k: pytest.fail("must not prepare"))
    assert client.post("/demo/sessions", data={"story": "pfas-fair"}).status_code == 302
    with client.session_transaction() as s:
        assert any("accessor" in m for _, m in s["_flashes"])


def _on_board(client, monkeypatch, slug, completed=()):
    story = load_stories()[slug]
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": slug}, story, set(completed)))
    return client.get("/demo/board").get_data(as_text=True)


def test_the_board_of_a_track_shows_its_setup_its_act_and_the_way_back(client, monkeypatch):
    s = load_stories()["pfas-gdpr"]
    html = htmllib.unescape(_on_board(client, monkeypatch, "pfas-gdpr"))
    assert s.title in html and s.setup.split(".")[0] in html
    assert html.count('<section class="pd-act') == 1 and "Protect them" in html and "Speaking the same language" not in html
    assert 'href="/demo/stories"' in html and "All tracks" in html
    assert "pillar=gdpr" in html and "pillar=fl" not in html
    assert "locked" not in html.split('data-guide="acts"', 1)[1].split("</section>", 1)[0]


def test_a_finished_track_says_so(client, monkeypatch):
    done = [m.slug for m in load_stories()["pfas-intake"].missions()]
    assert "This track is complete" in _on_board(client, monkeypatch, "pfas-intake", done)


def test_the_run_through_board_keeps_all_acts(client, monkeypatch):
    html = _on_board(client, monkeypatch, "pfas")
    assert html.count('<section class="pd-act') == 6 and "All tracks" in html
