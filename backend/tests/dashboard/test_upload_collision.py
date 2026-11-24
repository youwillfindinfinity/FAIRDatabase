"""/dashboard/upload refuses a name that is already in use (no database)."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.auth import decorators
from src.dashboard import routes as dash

MSG = "A dataset named {} already exists; rename the file and try again"


class Cur:
    description = []

    def __init__(self, physical, metadata):
        self.physical, self.metadata, self.last = physical, metadata, None

    def execute(self, sql, params=()):
        s = " ".join(str(sql).split())
        if s.startswith("SELECT to_regclass"):
            name = params[0].split('"')[1]
            self.last = [(name if name in self.physical else None,)]
        elif s.startswith("SELECT table_name FROM _fd.metadata_tables WHERE table_name = ANY"):
            self.last = [(n,) for n in self.metadata if n in params[0]]
        elif s.startswith("SELECT id FROM _fd.metadata_tables"):
            self.last = [(7,)]
        else:
            self.last = []

    def fetchone(self): return self.last[0] if self.last else None
    def fetchall(self): return list(self.last)
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self, physical=(), metadata=()):
        self.physical, self.metadata = set(physical), set(metadata)
        self.commits = self.rollbacks = 0

    def cursor(self): return Cur(self.physical, self.metadata)
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1
    def close(self): pass


@pytest.fixture
def setup(monkeypatch, tmp_path):
    app = app_module.create_app()
    app.config.update(TESTING=True, UPLOAD_FOLDER=str(tmp_path), PROPAGATE_EXCEPTIONS=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    monkeypatch.setattr(dash, "file_save_and_read",
                        lambda f: ([["pid", "a"], ["p1", "1"]], "study_1_ab.csv"))
    (tmp_path / "study_1_ab.csv").write_text("x")      # the file the stubbed reader "saved"; the route removes it
    created = []
    for name in ("pg_ensure_schema_and_metadata", "pg_insert_data_rows"):
        monkeypatch.setattr(dash, name, lambda *a, **k: None)
    monkeypatch.setattr(dash, "pg_create_data_table", lambda cur, s, t, c, p: created.append(t))
    monkeypatch.setattr(dash, "pg_insert_metadata", lambda *a, **k: None)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "a@test.com"
    return client, db, created, tmp_path


def post(client):
    import io
    return client.post("/dashboard/upload", data={"file": (io.BytesIO(b"x"), "study.csv")},
                       content_type="multipart/form-data")


def test_refuses_when_a_chunk_table_exists(setup):
    client, db, created, _ = setup
    db.physical.add("study_1_ab_p1")
    r = post(client)
    assert r.status_code == 409
    assert r.get_json()["message"] == MSG.format("study_1_ab")
    assert created == [] and db.commits == 0
    assert not (setup[3] / "study_1_ab.csv").exists()          # the saved file is removed again


def test_refuses_when_only_metadata_has_the_name(setup):
    client, db, created, _ = setup
    db.metadata.add("study_1_ab_p1")
    assert post(client).status_code == 409 and created == []


def test_free_name_still_uploads_and_emits(setup):
    from kernel import trace
    seen = []
    trace.add_listener(seen.append)
    try:
        r = post(setup[0])
    finally:
        trace.remove_listener(seen.append)
    assert r.status_code == 200 and setup[2] == ["study_1_ab_p1"]
    assert seen[0].event == "intake.dataset_loaded" and seen[0].technical["rows"] == 1
    assert seen[0].technical["dataset_id"] == 7
