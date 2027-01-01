"""Wording about identifying columns, the cap on fresh copies, what "Continue with my data" may offer, side guides of a
finished track and the history of linked datasets (no database: an in-memory SQLite runs the plain SQL)."""
import os
import re
import secrets
import sqlite3
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from kernel import trace
from plugins.pipeline_demo import loading, prepare, recorder, routes as demo_routes
from plugins.pipeline_demo.datasets import generate, pfas
from plugins.pipeline_demo.story import load_stories
from src.auth import decorators
from src.privacy.gdpr_routes import classify

USER, OTHER = str(uuid.uuid4()), str(uuid.uuid4())
SITES = ["St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic"]


# ---- what is said about names -------------------------------------------------------------------

def _all_texts():
    for s in load_stories().values():
        yield s.setup
        yield s.premise
        for m in s.missions():
            yield from (m.briefing, *m.hints, *(g.say for g in m.guide))


def _claims_removal(text):
    """A sentence saying names go away, other than by the protected copy."""
    return [x for x in re.split(r"(?<=[.;])\s+", " ".join(text.split()))
            if re.search(r"\bnames?\b.*\b(removed|not stored)\b|\bremov\w+ (the )?names\b|\bnames removed\b", x, re.I)
            and "protected copy" not in x]


def test_no_text_says_that_names_are_removed_when_the_data_is_loaded():
    assert _claims_removal("Names are removed and patient numbers hashed.")          # the check itself bites
    for text in _all_texts():
        assert not _claims_removal(text), text
    with open(demo_routes.__file__, encoding="utf-8") as fh:
        source = fh.read()
    assert "Names are removed" not in source


PLAN_WORDS = ("names are always left out; other identifying details are made less precise or removed as you choose in the "
              "plan; a detail you leave unticked is copied unchanged")


def test_the_gdpr_and_intake_texts_say_what_really_happens():
    stories = load_stories()
    gdpr, intake = stories["pfas-gdpr"], stories["pfas-intake"].mission("find-identifiers")
    briefing = " ".join(gdpr.mission("find-risk").briefing.split())
    for text in (briefing, " ".join(intake.briefing.split())):
        assert "by a hash when the data" in text and "still in the loaded data (only you can see it)" in text
        assert "protected copy" in text
    for text in (" ".join(gdpr.setup.split()), " ".join(intake.briefing.split()), " ".join(demo_routes.identifiers_noted(None).split())):
        assert PLAN_WORDS in text
    assert "still in the loaded data (only you can see it)" in " ".join(gdpr.setup.split())


def test_no_story_text_promises_a_keyed_hash():
    """Whether the hash is keyed depends on the server's settings: only what the server says at run time may claim it."""
    for text in _all_texts():
        assert "keyed" not in text.lower() and "secret key held by the server" not in text, text


@pytest.mark.parametrize("algorithm, said, unsaid", [
    ("HMAC-SHA256", "replaced by a keyed hash", "plain hash"),
    ("SHA-256", "replaced by a plain hash; an admin should set the pseudonym key", "keyed"),
    (None, "replaced by a hash", "keyed"),
])
def test_the_message_after_the_review_names_the_hash_the_server_used(monkeypatch, algorithm, said, unsaid):
    app = app_module.create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    story = load_stories()["pfas"]
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: Lite())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(demo_routes, "_session_context", lambda: ({"id": 9, "mode": "local"}, story, set()))
    monkeypatch.setattr(loading, "dataset_in_session", lambda *a: "t1")
    monkeypatch.setattr(loading, "identifier_hits", lambda *a: [])
    monkeypatch.setattr(loading, "identifiers_already_reviewed", lambda *a: False)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [{"dataset_id": 7, "site": SITES[0], "first_table": "x"}])
    monkeypatch.setattr(loading, "pseudonym_example",
                        lambda *a: None if algorithm is None else (7, algorithm, "SE-1", "ab"))
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    assert c.post("/demo/datasets/7/identifiers", data={"reviewed": "on"}).status_code == 302
    with c.session_transaction() as s:
        (message,) = [m for _, m in s["_flashes"]]
    assert said in message and unsaid not in message


def test_the_protected_copy_does_leave_the_name_column_out():
    """The text rests on this: the name column is a direct identifier, and direct identifiers are never copied."""
    for site in pfas.build().sites:
        header = [c.replace(" ", "") for c in site.columns]
        classes = classify(header, [list(r[1:]) for r in site.rows])
        names = [c for c in header if "name" in c.lower()]
        assert names and set(names) <= set(classes["direct"]), (site.name, header, classes)


def test_the_federated_briefing_names_what_travels():
    text = " ".join(load_stories()["pfas-fl"].mission("train").briefing.split())
    assert "only model updates and a few shared summary numbers (means, spreads, counts) travel; no patient record does" in text


# ---- the plain SQL, run for real ----------------------------------------------------------------

class Lite:
    """A psycopg2-shaped wrapper around SQLite for the plugin's plain SELECT/INSERT statements."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("ATTACH ':memory:' AS _fd")
        self.db.execute("CREATE TABLE _fd.pipeline_demo_sessions (id integer, owner_id text, story_slug text)")
        self.db.execute("CREATE TABLE _fd.pipeline_demo_datasets (session_id integer, dataset_id integer, table_name "
                        "text, site text, role text, owner_id text)")
        self.db.execute("CREATE TABLE _fd.dataset_versions (dataset_id integer, source_dataset_id integer, kind text, "
                        "owner_id text, demo_hidden integer)")
        self.db.execute("CREATE TABLE _fd.metadata_tables (id integer, main_table text, owner_id text)")

    def marker(self, session, owner, dataset, site, slug="pfas", copied=False):
        if not self.db.execute("SELECT 1 FROM _fd.pipeline_demo_sessions WHERE id = ?", (session,)).fetchone():
            self.db.execute("INSERT INTO _fd.pipeline_demo_sessions VALUES (?, ?, ?)", (session, owner, slug))
        self.db.execute("INSERT INTO _fd.pipeline_demo_datasets VALUES (?, ?, ?, ?, 'main', ?)",
                        (session, dataset, f"t{dataset}", site, owner))
        if copied:
            self.db.execute("INSERT INTO _fd.dataset_versions VALUES (?, ?, 'standardised', ?, 1)",
                            (dataset + 100, dataset, owner))

    def cursor(self, **kw):
        lite = self

        class C:
            rows = []

            def __enter__(self): return self
            def __exit__(self, *a): return False

            def execute(self, sql, params=()):
                if "to_regclass" in sql:
                    self.rows = [(True,)]
                    return
                if "pg_advisory" in sql or "SAVEPOINT" in sql:
                    self.rows = []
                    return
                args = []
                parts = sql.split("%s")
                out = parts[0]
                for value, part in zip(params, parts[1:]):
                    if isinstance(value, list):
                        assert out.endswith("= ANY(")
                        out = out[:-len("= ANY(")] + "IN (" + ",".join("?" * len(value))
                        args.extend(value)
                    else:
                        out += "?"
                        args.append(value)
                    out += part
                self.rows = lite.db.execute(out, args).fetchall()

            def fetchone(self): return self.rows[0] if self.rows else None
            def fetchall(self): return self.rows
        return C()

    def commit(self): self.db.commit()
    def rollback(self): pass
    def close(self): pass


def _sets(db, owner, base, session, **kw):
    for i, site in enumerate(SITES):
        db.marker(session, owner, base + i, site, **kw)


def test_reuse_only_ever_finds_the_owners_datasets():
    db = Lite()
    _sets(db, USER, 1, 1, copied=True)
    _sets(db, OTHER, 11, 2, copied=True)                                      # newer ids, another owner
    found = loading.reusable_datasets(db, USER, load_stories()["pfas-gdpr"])
    assert [r["dataset_id"] for r in found["standardised"]] == [1, 2, 3]
    assert loading.reusable_datasets(db, str(uuid.uuid4()), load_stories()["pfas-gdpr"]) == {}


def test_a_loaded_start_continues_with_unstandardised_data_only():
    db = Lite()
    _sets(db, USER, 1, 1)
    _sets(db, USER, 4, 2, copied=True)
    found = loading.reusable_datasets(db, USER, load_stories()["pfas-standardisation"])
    assert [r["dataset_id"] for r in found["loaded"]] == [1, 2, 3]
    assert [r["dataset_id"] for r in found["standardised"]] == [4, 5, 6]


def test_history_of_datasets_linked_into_several_sessions_is_dropped_once(monkeypatch):
    db = Lite()
    _sets(db, USER, 1, 1, copied=True)
    _sets(db, OTHER, 11, 2)
    for session in (3, 4):
        loading.link_datasets(db, session, USER, loading.reusable_datasets(db, USER, load_stories()["pfas-gdpr"])["standardised"])
    dropped = []
    monkeypatch.setattr(loading.kd, "drop_datasets", lambda cur, owner, tables: dropped.append((owner, tables)) or len(tables))
    for i in (101, 102, 103):
        db.db.execute("INSERT INTO _fd.metadata_tables VALUES (?, ?, ?)", (i, f"std{i}", USER))
    for i in (1, 2, 3):
        db.db.execute("INSERT INTO _fd.metadata_tables VALUES (?, ?, ?)", (i, f"t{i}", USER))
    with db.cursor() as cur:
        assert loading.drop_user_demo_datasets(cur, USER) == 6
        ids = loading.demo_dataset_ids(cur, USER)
    (owner, tables), = dropped
    assert owner == USER and sorted(tables) == ["std101", "std102", "std103", "t1", "t2", "t3"]
    assert sorted(ids) == [1, 2, 3, 101, 102, 103]


def test_at_four_sets_no_fresh_copy_is_made():
    db = Lite()
    story = load_stories()["pfas-fair"]
    for n in range(3):
        _sets(db, USER, 1 + 3 * n, n + 1)
    _sets(db, OTHER, 100, 50)
    loading.link_datasets(db, 9, USER, [dict(site=SITES[0], role="main", dataset_id=1, table_name="t1")])   # a link is no copy
    with db.cursor() as cur:
        assert not loading.copies_at_cap(cur, USER, story, SITES)
    _sets(db, USER, 10, 4)
    with db.cursor() as cur:
        assert loading.copies_at_cap(cur, USER, story, SITES)
        assert not loading.copies_at_cap(cur, USER, story, ["Northgate Hospital"])
    assert loading.MAX_SETS == 4
    assert "Delete my demo history to make room" in loading.TOO_MANY and "Continue" not in loading.TOO_MANY
    assert "Delete my demo history to make room" in loading.TOO_MANY_CONTINUE and "Continue with my data" in loading.TOO_MANY_CONTINUE


def test_load_sites_refuses_a_fifth_set_under_an_owner_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    seen = []

    class Cur:
        def execute(self, sql, params=()): seen.append((sql, params)); self.sql = sql
        def fetchone(self): return (True,) if "to_regclass" in self.sql else (4,)
        def fetchall(self): return [] if "SELECT site" in self.sql else [(s, 4) for s in SITES]
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class DB:
        def cursor(self, **kw): return Cur()
        def commit(self): pytest.fail("nothing to commit")
        def rollback(self): pass

    monkeypatch.setattr(loading.kd, "create_owned_dataset", lambda *a, **k: pytest.fail("no copy"))
    with pytest.raises(loading.TooManyCopies):
        loading.load_sites(DB(), 9, USER, load_stories()["pfas-fair"], ("main", "party"))
    locks = [p for s, p in seen if "pg_advisory_xact_lock" in s]
    assert (f"pd_copies:{USER}",) in locks


def test_prepare_says_the_cap_sentence(monkeypatch):
    def refuse(*a):
        raise loading.TooManyCopies(loading.TOO_MANY)
    monkeypatch.setattr(loading, "load_sites", refuse)
    app = app_module.create_app()
    with app.test_request_context():
        assert prepare.prepare(Lite(), 9, USER, load_stories()["pfas-fair"], False) == [("warning", loading.TOO_MANY)]


# ---- continuing the federated track -------------------------------------------------------------

def _rows():
    return [{"site": s, "role": "main", "dataset_id": 1 + i, "table_name": f"t{i}"} for i, s in enumerate(SITES)]


@pytest.mark.parametrize("left, spent", [([None, None, None], False), ([20.0, 10.0, None], False),
                                         ([20.0, 9.5, 20.0], True), ([None, 0.0, None], True)])
def test_a_chain_with_less_than_one_default_run_left_cannot_be_continued(monkeypatch, left, spent):
    monkeypatch.setattr(loading.kfl, "remaining", lambda cur, ids, owner: left[ids[0] - 1])
    assert loading.kfl.DEFAULT_RUN_EPSILON == 10.0
    assert loading.budget_spent(Lite(), USER, _rows()) is spent


def test_an_unreadable_budget_is_not_offered(monkeypatch):
    def boom(*a):
        raise RuntimeError("x")
    monkeypatch.setattr(loading.kfl, "remaining", boom)
    assert loading.budget_spent(Lite(), USER, _rows()) is True


def test_prepare_takes_fresh_data_when_the_budget_is_spent(monkeypatch):
    calls = []
    monkeypatch.setattr(loading, "reusable_datasets", lambda db, owner, story, usable=None: {} if usable else {"standardised": _rows()})
    monkeypatch.setattr(loading, "budget_spent", lambda db, owner, rows: True)
    monkeypatch.setattr(loading, "link_datasets", lambda *a: pytest.fail("must not link"))
    monkeypatch.setattr(loading, "load_sites", lambda *a: calls.append("load"))
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {})
    app = app_module.create_app()
    with app.test_request_context():
        messages = prepare.prepare(Lite(), 9, USER, load_stories()["pfas-fl"], True)
    assert calls == ["load"] and messages[0] == ("info", demo_routes.BUDGET_SPENT)


# ---- the pages ----------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False, WTF_CSRF_ENABLED=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: Lite())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(recorder, "latest_progress", lambda db, owner: {})
    monkeypatch.setattr(loading, "reusable_datasets",
                        lambda db, owner, story, usable=None: {} if usable else {"standardised": _rows(), "loaded": _rows()})
    monkeypatch.setattr(loading, "budget_spent", lambda db, owner, rows: False)
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [])
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "c@test.com"
    return c


def _card(html, slug):
    return html.split(f'id="pd-track-{slug}"', 1)[1].split("</li>", 1)[0]


def test_the_menu_offers_only_fresh_data_when_the_budget_is_spent_and_says_why(client, monkeypatch):
    html = client.get("/demo/stories").get_data(as_text=True)
    assert "Continue with my data" in _card(html, "pfas-fl")
    monkeypatch.setattr(loading, "budget_spent", lambda db, owner, rows: True)
    html = client.get("/demo/stories").get_data(as_text=True)
    fl = _card(html, "pfas-fl")
    assert "Continue with my data" not in fl and "Start with fresh data" in fl and demo_routes.BUDGET_SPENT in fl
    assert "Continue with my data" in _card(html, "pfas-gdpr")               # other tracks do not spend it


def test_the_menu_says_which_tracks_start_with_prepared_data(client):
    html = " ".join(client.get("/demo/stories").get_data(as_text=True).split())
    intro = html.split("Pick one module.", 1)[1].split("<ul", 1)[0]
    stories = load_stories()
    intro = intro.split("</p>")[0]
    prepared, rest = intro.split("Start with nothing loaded:")
    nothing, soon = rest.split("Not available yet:")
    for name in ("standardisation", "fair", "gdpr", "fl"):
        assert stories[f"pfas-{name}"].title in prepared
    assert stories["pfas-intake"].title not in prepared and stories["pfas-intake"].title in nothing
    assert stories["pfas-passport"].title in soon and stories["pfas-passport"].title not in prepared + nothing


@pytest.mark.parametrize("slug, offered", [("pfas-fair", True), ("pfas-fl", False)])
def test_at_the_cap_a_fresh_start_is_refused_before_the_open_session_ends(client, monkeypatch, slug, offered):
    """Continue is only mentioned when this card shows it (the federated card has none when every budget is spent)."""
    monkeypatch.setattr(loading, "copies_at_cap", lambda cur, owner, story, sites: True)
    monkeypatch.setattr(loading, "budget_spent", lambda db, owner, rows: not offered)
    monkeypatch.setattr(recorder, "start_session", lambda *a, **k: pytest.fail("must not start"))
    r = client.post("/demo/sessions", data={"story": slug, "data": "fresh"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo/stories")
    with client.session_transaction() as s:
        assert s["_flashes"] == [("warning", loading.TOO_MANY_CONTINUE if offered else loading.TOO_MANY)]


def test_at_the_cap_continuing_still_starts(client, monkeypatch):
    monkeypatch.setattr(loading, "copies_at_cap", lambda cur, owner, story, sites: True)
    monkeypatch.setattr(recorder, "start_session", lambda *a, **k: 9)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(demo_routes.prepare_data, "prepare", lambda *a: [])
    r = client.post("/demo/sessions", data={"story": "pfas-fair", "data": "keep"})
    assert r.headers["Location"].endswith("/demo/board")


def test_starting_sessions_is_rate_limited_per_user(client, monkeypatch):
    monkeypatch.setattr(recorder, "start_session", lambda *a, **k: 9)
    monkeypatch.setattr(demo_routes.audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(loading, "copies_at_cap", lambda *a: False)
    codes = [client.post("/demo/sessions", data={"story": "pfas"}).status_code for _ in range(21)]
    assert codes[:20] == [302] * 20 and codes[20] == 429


def test_a_finished_track_still_offers_the_side_guides_of_its_act(client, monkeypatch):
    for slug, expected in (("pfas-fl", ["add-site"]), ("pfas", [])):
        story = load_stories()[slug]
        done = {m.slug for m in story.missions() if m.kind == "main"}
        monkeypatch.setattr(demo_routes, "_session_context",
                            lambda: ({"id": 9, "mode": "local", "story_slug": slug}, story, done))
        state = client.get("/demo/api/state").get_json()
        assert state["current"] is None
        assert [s["mission"] for s in state["side_guides"]] == expected
        assert state["story"]["track"] is (slug != "pfas")


# ---- old runs stay out of a new session ---------------------------------------------------------

def test_events_of_a_run_older_than_the_session_are_not_recorded():
    stored = []

    class Cur:
        def __init__(self): self.row = None
        def execute(self, sql, params=()):
            if "story_slug, mode" in sql:
                self.row = {"story_slug": "pfas-fl", "mode": "local", "started_at": "T"}
            elif "to_regclass" in sql:
                self.row = (True,)
            elif "fl_task_runs" in sql:
                assert params == ("T", params[1])
                self.row = (params[1] == "new",)
            elif "count(*)" in sql:
                self.row = (0,)
            elif sql.startswith("INSERT INTO _fd.pipeline_demo_events"):
                stored.append(params[1])
                self.row = None
            else:
                self.row = ("train",) if "pipeline_demo_progress (" in sql else None
        def fetchone(self): return self.row
        def fetchall(self): return []
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class DB:
        def cursor(self, **kw): return Cur()
        def commit(self): pass
        def rollback(self): pass

    from kernel.trace import TraceEvent

    def finished(task):
        return TraceEvent("fl.training_finished", "p", {"task_id": task, "dataset_id": 1, "kind": "horizontal",
                          "status": "completed", "sites": 3, "rounds": 1, "epsilon_spent": 1.0}, pillar="fl")

    assert recorder.record_events(DB(), 9, USER, [finished("old")]) == [] and stored == []
    assert recorder.record_events(DB(), 9, USER, [finished("new")]) == ["train"] and stored == ["fl.training_finished"]


# ---- no dead ends at the cap --------------------------------------------------------------------

NORTHGATE = "Northgate Hospital"


def _four_sets(db):
    for n in range(4):
        _sets(db, USER, 1 + 3 * n, n + 1, copied=True)
        db.db.execute("INSERT INTO _fd.pipeline_demo_datasets VALUES (?, ?, ?, ?, 'held_back', ?)",
                      (n + 1, 50 + n, f"t{50 + n}", NORTHGATE, USER))
    db.db.execute("INSERT INTO _fd.pipeline_demo_sessions VALUES (9, ?, 'pfas-fl')", (USER,))


@pytest.mark.parametrize("spent, linked", [((), 53), ((53,), 52), ((50, 51, 52, 53), 53)])
def test_at_the_cap_adding_a_site_links_the_newest_usable_copy(monkeypatch, tmp_path, spent, linked):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    db = Lite()
    _four_sets(db)
    monkeypatch.setattr(loading, "budget_spent", lambda db_, owner, rows: any(r["dataset_id"] in spent for r in rows))
    monkeypatch.setattr(loading.kd, "create_owned_dataset", lambda *a, **k: pytest.fail("no copy"))
    done = loading.load_sites(db, 9, USER, load_stories()["pfas-fl"], ("held_back",))
    assert [(site.name, made) for site, made in done] == [(NORTHGATE, None)]
    got = db.db.execute("SELECT dataset_id, role FROM _fd.pipeline_demo_datasets WHERE session_id = 9").fetchall()
    assert got == [(linked, "held_back")]


def test_an_unreadable_budget_keeps_the_lock_and_what_the_load_already_wrote(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    db = Lite()
    _four_sets(db)

    def boom(*a):
        raise RuntimeError("x")
    monkeypatch.setattr(loading.kfl, "remaining", boom)
    monkeypatch.setattr(recorder, "_safe_rollback", lambda db_: pytest.fail("the whole transaction was rolled back"))
    done = loading.load_sites(db, 9, USER, load_stories()["pfas-fl"], ("held_back",))
    assert [(site.name, made) for site, made in done] == [(NORTHGATE, None)]
    got = db.db.execute("SELECT dataset_id FROM _fd.pipeline_demo_datasets WHERE session_id = 9").fetchall()
    assert got == [(53,)]


def test_at_the_cap_the_main_sites_are_still_refused_without_naming_continue(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    db = Lite()
    _four_sets(db)
    with pytest.raises(loading.TooManyCopies) as exc:
        loading.load_sites(db, 9, USER, load_stories()["pfas-fl"], ("main", "party"))
    assert str(exc.value) == loading.TOO_MANY


def test_the_board_says_the_linked_site_was_added(client, monkeypatch):
    story = load_stories()["pfas-fl"]
    monkeypatch.setattr(demo_routes, "_session_context", lambda: ({"id": 9, "mode": "local"}, story, set()))
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [{"role": "main"}])
    ref = generate.site_files(story.dataset)[-1][0]
    monkeypatch.setattr(loading, "load_sites", lambda *a: [(ref, None)])
    client.post("/demo/datasets/add-site")
    with client.session_transaction() as s:
        assert s["_flashes"] == [("info", demo_routes.LINKED_SITE)]


def test_the_federated_track_continues_with_the_newest_set_that_has_budget(monkeypatch):
    db = Lite()
    _sets(db, USER, 1, 1, copied=True)
    _sets(db, USER, 4, 2, copied=True)
    story = load_stories()["pfas-fl"]
    monkeypatch.setattr(loading, "budget_spent", lambda db_, owner, rows: any(r["dataset_id"] in (4, 6) for r in rows))
    rows, spent = loading.continuable(db, USER, story)
    assert [r["dataset_id"] for r in rows] == [1, 5, 3] and not spent          # per site
    monkeypatch.setattr(loading, "budget_spent", lambda *a: True)
    assert loading.continuable(db, USER, story) == (None, True)
    rows, spent = loading.continuable(db, USER, load_stories()["pfas-gdpr"])     # other tracks: the newest
    assert [r["dataset_id"] for r in rows] == [4, 5, 6] and not spent


# ---- a board that announces a finished run ------------------------------------------------------

def test_the_board_shows_the_mission_an_announced_run_completes(client, monkeypatch):
    story = load_stories()["pfas-fl"]
    done = set()
    monkeypatch.setattr(demo_routes, "_session_context", lambda: ({"id": 9, "mode": "local"}, story, set(done)))
    monkeypatch.setattr(demo_routes.kernel_jobs, "announce",
                        lambda db, owner: trace.emit("fl.training_finished", plain="p", technical={}, pillar="fl"))
    monkeypatch.setattr(recorder, "record_events", lambda db, sid, owner, events: done.add("train") or ["train"])
    monkeypatch.setattr(recorder, "completed_missions", lambda db, sid: set(done))
    with client.session_transaction() as s:
        s["demo_session_id"] = 9
    html = client.get("/demo/board").get_data(as_text=True)
    assert "This track is complete" in html and "<strong>1 of " in html


# ---- what to do when a budget is used up --------------------------------------------------------

def _advice_db():
    db = Lite()
    _sets(db, USER, 1, 1, copied=True)                                      # originals 1..3, standardised 101..103
    db.db.execute("INSERT INTO _fd.dataset_versions VALUES (201, 101, 'protected', ?, 1)", (USER,))
    return db


@pytest.mark.parametrize("ids, session_id, left, expected", [
    ([101], 1, 2.0, "smaller"), ([201], 1, 1.0, "smaller"), ([1], 1, 0.5, "over"), ([101], 1, 0.0, "over"),
    ([999], 1, 2.0, None), ([101], 2, 2.0, None), ([101], None, 2.0, None),
])
def test_advice_is_given_for_the_demo_sessions_datasets_only(ids, session_id, left, expected):
    app = app_module.create_app()
    db = _advice_db()
    with app.test_request_context():
        from flask import session
        if session_id is not None:
            session["demo_session_id"] = session_id
        with db.cursor() as cur:
            advice = demo_routes.budget_advice(cur, USER, ids, left)
    if expected is None:
        assert advice is None
    else:
        assert "federated learning track" in advice and "Start with fresh data" in advice
        assert ("smaller epsilon" in advice) is (expected == "smaller")
