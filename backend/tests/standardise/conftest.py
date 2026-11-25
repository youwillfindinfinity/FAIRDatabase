"""Fixtures of the standardise page tests: a logged-in curator who owns dataset 7, store stubs, event capture."""
import os
import secrets

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from kernel import trace
from src.auth import decorators
from src.datasets.loader import CreatedDataset
from src.standardise import routes as std_routes, store
from std_helpers import DB, HEADER, PATIENTS, ROWS, SOURCE, SUGGESTED, USER


@pytest.fixture
def events():
    got = []
    trace.add_listener(got.append)
    yield got
    trace.remove_listener(got.append)


@pytest.fixture
def ctx(monkeypatch):
    """Every store function is replaced by a recording stub; the tables exist."""
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    state = {"saved": [], "units": {}, "mappings": list(SUGGESTED), "created": [], "order": []}
    monkeypatch.setattr(store, "tables_ready", lambda cur: True)
    monkeypatch.setattr(store, "own_dataset", lambda cur, ds, user: SOURCE if ds == 7 and user == USER else None)
    monkeypatch.setattr(store, "version_row", lambda cur, ds: None)
    monkeypatch.setattr(std_routes, "assert_can_modify_dataset", lambda *a: None)
    monkeypatch.setattr(store, "read_header", lambda cur, source, user: ("pat_no", HEADER))
    monkeypatch.setattr(store, "lock_dataset", lambda cur, ds: state["order"].append("lock"))
    monkeypatch.setattr(store, "read_dataset",
                        lambda cur, source, user: (state["order"].append("read"), ("pat_no", HEADER, PATIENTS, ROWS))[1])
    monkeypatch.setattr(store, "load_mappings", lambda cur, ds: state["mappings"])
    monkeypatch.setattr(store, "save_mappings", lambda cur, ds, owner, m: state["saved"].append(list(m)))
    monkeypatch.setattr(store, "save_units", lambda cur, ds, owner, u: state["units"].update(u))

    def create(cur, **kw):
        state["created"].append(kw)
        return CreatedDataset(dataset_id=99, table_name="t_std", chunk_tables=["t_std_p1"])

    monkeypatch.setattr(store, "create_version", create)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    client.state, client.db = state, db
    return client
