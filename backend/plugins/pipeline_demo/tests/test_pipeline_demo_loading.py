"""Loading sites from the files on disk (stubbed cursor and loader; no database)."""
import pytest

from kernel import datasets as kd
from plugins.pipeline_demo import loading
from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.story import load_stories


class Cur:
    def __init__(self, have=()):
        self.have, self.sql, self.params, self.last = list(have), [], [], []
        self.missing, self.preset = False, None

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.sql.append(s)
        self.params.append(params)
        if self.missing and "pipeline_demo_datasets" in s and not s.startswith("SELECT to_regclass"):
            raise RuntimeError('relation "_fd.pipeline_demo_datasets" does not exist')
        if s.startswith("SELECT to_regclass"):
            self.last = [(None,)] if self.missing else [("_fd.pipeline_demo_datasets",)]
        elif self.preset is not None:
            self.last = self.preset
        elif s.startswith("SELECT site FROM"):          # other statements keep the rows a test preset
            self.last = [(h,) for h in self.have]

    def fetchall(self): return list(self.last)
    def fetchone(self): return self.last[0] if self.last else None
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self, cur): self.cur, self.commits, self.rollbacks = cur, 0, 0
    def cursor(self): return self.cur
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    made = []

    def fake_create(cur, *, owner_id, name, columns, rows, patient_col, description, origin):
        made.append(dict(name=name, owner=owner_id, columns=list(columns), rows=len(rows), pcol=patient_col, first_id=rows[0][0]))
        return kd.CreatedDataset(dataset_id=len(made), table_name=f"t{len(made)}", chunk_tables=[f"t{len(made)}_p1"])

    monkeypatch.setattr(loading.kd, "create_owned_dataset", fake_create)
    return made, load_stories()["pfas"]


def test_load_creates_main_and_party_sites_and_one_marker_each(setup):
    made, story = setup
    cur = Cur()
    out = loading.load_sites(DB(cur), 5, "u1", story, ("main", "party"))
    assert [m["name"] for m in made] == ["pfas St. Elara Hospital", "pfas Ridgeway Medical Centre",
                                         "pfas Harbourview Clinic"]
    assert all(m["owner"] == "u1" for m in made) and made[0]["pcol"] == "patient_nr" and made[0]["rows"] == 400
    markers = [p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.pipeline_demo_datasets")]
    assert [m[:5] for m in markers][0] == (5, 1, "t1", "St. Elara Hospital", "main")
    assert len(markers) == 3 and len(out) == 3


def test_load_reads_the_files_not_the_generator(setup, tmp_path):
    made, story = setup
    path = generate.site_files("pfas_consortium")[0][1]
    generate.materialise("pfas_consortium")
    text = path.read_text(encoding="utf-8").replace("SE-00001", "ZZ-00001", 1)   # edit one cell on disk
    path.write_text(text, encoding="utf-8")
    generate._verified.add(("pfas_consortium", str(tmp_path)))       # as after a normal first request
    loading.load_sites(DB(Cur()), 5, "u1", story, ("main", "party"))
    assert made[0]["rows"] == 400 and made[0]["first_id"] == "ZZ-00001"


def test_second_call_loads_nothing(setup):
    made, story = setup
    cur = Cur(have=["St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic"])
    assert loading.load_sites(DB(cur), 5, "u1", story, ("main", "party")) == []
    assert made == []


def test_held_back_site_is_added_once(setup):
    made, story = setup
    cur = Cur()
    assert len(loading.load_sites(DB(cur), 5, "u1", story, ("held_back",))) == 1
    assert made[0]["name"] == "pfas Northgate Hospital"
    cur2 = Cur(have=["Northgate Hospital"])
    assert loading.load_sites(DB(cur2), 5, "u1", story, ("held_back",)) == []


def test_a_failure_commits_nothing(setup, monkeypatch):
    made, story = setup

    def boom(*a, **k):
        raise RuntimeError("db")

    monkeypatch.setattr(loading.kd, "create_owned_dataset", boom)
    db = DB(Cur())
    with pytest.raises(RuntimeError):
        loading.load_sites(db, 5, "u1", story, ("main",))
    assert db.commits == 0


def test_hidden_provider_hides_tables_of_other_owners_only():
    cur = Cur()
    cur.last = []
    loading.hidden_provider(cur, "me")
    assert "d.owner_id <> %s" in cur.sql[0] and cur.params[0] == ("me",)


def test_drop_user_demo_datasets_uses_markers(monkeypatch):
    cur = Cur()
    cur.preset = [("t1",), ("t2",)]
    seen = {}
    monkeypatch.setattr(loading.kd, "drop_datasets", lambda c, owner, tables: seen.update(owner=owner, tables=tables) or 2)
    assert loading.drop_user_demo_datasets(cur, "u1") == 2
    assert seen == {"owner": "u1", "tables": ["t1", "t2"]}
    assert "SELECT DISTINCT table_name FROM _fd.pipeline_demo_datasets WHERE owner_id" in cur.sql[1]


def test_a_failing_load_discards_the_events_of_the_request(setup, monkeypatch):
    """The loader emits intake.dataset_loaded before the commit; a failure must not keep that event."""
    from flask import Flask, g, session
    from kernel import trace
    from plugins.pipeline_demo import recorder

    made, story = setup

    def emit_then_fail(*a, **k):
        trace.emit("intake.dataset_loaded", plain="x", technical={"dataset_id": 1, "rows": 1, "columns": 2},
                   pillar="intake")
        raise RuntimeError("db")

    monkeypatch.setattr(loading.kd, "create_owned_dataset", emit_then_fail)
    trace.add_listener(recorder.on_trace)               # the plugin registers it; adding twice is harmless
    app = Flask(__name__)
    app.secret_key = "test"
    with app.test_request_context("/"):
        session["demo_session_id"] = 5
        with pytest.raises(RuntimeError):
            loading.load_sites(DB(Cur()), 5, "u1", story, ("main",))
        assert getattr(g, recorder._BUFFER, []) == []


def test_a_successful_load_keeps_the_events_of_the_request(setup, monkeypatch):
    from flask import Flask, g, session
    from kernel import trace
    from plugins.pipeline_demo import recorder

    made, story = setup

    def emit_and_create(cur, *, owner_id, name, columns, rows, patient_col, description, origin):
        trace.emit("intake.dataset_loaded", plain="x", technical={"dataset_id": 1, "rows": 1, "columns": 2},
                   pillar="intake")
        return kd.CreatedDataset(dataset_id=1, table_name="t1", chunk_tables=["t1_p1"])

    monkeypatch.setattr(loading.kd, "create_owned_dataset", emit_and_create)
    trace.add_listener(recorder.on_trace)
    app = Flask(__name__)
    app.secret_key = "test"
    with app.test_request_context("/"):
        session["demo_session_id"] = 5
        loading.load_sites(DB(Cur()), 5, "u1", story, ("held_back",))
        assert len(getattr(g, recorder._BUFFER)) == 1


def test_unwritable_or_unreadable_files_raise_a_plain_load_error(setup, monkeypatch):
    made, story = setup

    def cannot_write(*a, **k):
        raise generate.MaterialiseError("Cannot write the demo dataset files")

    monkeypatch.setattr(generate, "materialise", cannot_write)
    db = DB(Cur())
    with pytest.raises(loading.LoadError, match="Cannot write"):
        loading.load_sites(db, 5, "u1", story, ("main",))
    assert made == [] and db.commits == 0


def test_a_bad_file_on_disk_raises_a_plain_load_error(setup, tmp_path):
    made, story = setup
    generate.materialise("pfas_consortium")
    generate.site_files("pfas_consortium")[0][1].write_bytes(b"\xff\xfe\x00bad")
    generate._verified.add(("pfas_consortium", str(tmp_path)))
    with pytest.raises(loading.LoadError, match="could not be read"):
        loading.load_sites(DB(Cur()), 5, "u1", story, ("main", "party"))


def test_a_second_site_failing_rolls_everything_back(setup, monkeypatch):
    made, story = setup
    real = loading.kd.create_owned_dataset

    def second_fails(cur, **k):
        if made:
            raise loading.LoadError("second site failed")
        return real(cur, **k)

    monkeypatch.setattr(loading.kd, "create_owned_dataset", second_fails)
    db = DB(Cur())
    with pytest.raises(loading.LoadError):
        loading.load_sites(db, 5, "u1", story, ("main", "party"))
    assert db.rollbacks == 1 and db.commits == 0 and len(made) == 1


def test_load_site_file_failure_rolls_back(setup, monkeypatch):
    made, story = setup
    monkeypatch.setattr(loading.kd, "create_owned_dataset", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sql")))
    site, path = loading._files(story)[0]
    db = DB(Cur())
    with pytest.raises(RuntimeError):
        loading.load_site_file(db, 5, "u1", story, site, path)
    assert db.rollbacks == 1 and db.commits == 0


def test_a_missing_marker_table_is_a_plain_error_and_loads_nothing(setup):
    made, story = setup
    cur = Cur()
    cur.missing = True
    db = DB(cur)
    with pytest.raises(loading.NotSetUp):
        loading.load_sites(db, 5, "u1", story, ("main",))
    assert made == [] and db.commits == 0
    site, path = loading._files(story)[0]
    with pytest.raises(loading.NotSetUp):
        loading.load_site_file(db, 5, "u1", story, site, path)


def test_session_datasets_and_drop_tolerate_a_missing_marker_table():
    cur = Cur()
    cur.missing = True
    assert loading.session_datasets(DB(cur), 5) == []
    assert loading.drop_user_demo_datasets(cur, "u1") == 0


def test_identifier_hits_are_deduplicated_across_chunks(monkeypatch):
    class C:
        def __init__(self): self.q, self.last = [], []
        def execute(self, sql, params=()):
            s = " ".join(sql.split())
            if s.startswith("SELECT table_name FROM _fd.metadata_tables"):
                self.last = [("t_p1",), ("t_p2",)]
            elif "information_schema" in s:
                self.last = [("rowid_x",), ("full_name",)]
            else:
                self.last = [("Anna", "x")]
        def fetchall(self): return self.last
    monkeypatch.setattr(loading.privacy, "detect_identifier_columns",
                        lambda h, rows: [loading.privacy.IdentifierHit("full_name", "direct", "r")])
    hits = loading.identifier_hits(C(), "u", "t")
    assert [h.column for h in hits] == ["full_name"]
