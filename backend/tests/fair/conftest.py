"""Fixtures of the FAIR page tests: a logged-in curator who owns dataset 7, store stubs, event capture."""
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from kernel import trace
from src.auth import decorators
from src.fair import routes as fair_routes, store
from src.standardise import store as std_store

USER = str(uuid.uuid4())
SOURCE = {"id": 7, "table_name": "t_p1", "main_table": "t", "description": "d", "origin": "o"}


class Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self): self.commits = self.rollbacks = 0
    def cursor(self): return Cur()
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1
    def close(self): pass


@pytest.fixture
def events():
    got = []
    trace.add_listener(got.append)
    yield got
    trace.remove_listener(got.append)


@pytest.fixture
def ctx(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    state = {"metadata": None, "identifier": "", "saved": [], "scores": [], "minted": [], "view": None}
    monkeypatch.setattr(store, "tables_ready", lambda cur: True)
    monkeypatch.setattr(std_store, "own_dataset", lambda cur, ds, user: SOURCE if ds == 7 and user == USER else None)
    monkeypatch.setattr(std_store, "list_datasets", lambda cur, user: [
        {"id": 7, "main_table": "t", "description": "d", "version_id": None, "versions": 0, "is_version": False}])
    monkeypatch.setattr(fair_routes, "assert_can_modify_dataset", lambda *a: None)
    monkeypatch.setattr(store, "load_metadata", lambda cur, ds, owner: state["metadata"])
    monkeypatch.setattr(store, "save_metadata", lambda cur, ds, owner, md: (state["saved"].append(md), state.update(metadata=md)))

    def load_view(cur, ds, owner, base="", configured=False):
        from src.fair.view import View
        ident = state["identifier"]
        return View(dataset_id=ds, metadata=state["metadata"], identifier=ident,
                    landing_url=(f"{base}/fair/id/{ident}" if ident and base else ""),
                    public_url_configured=bool(configured and base))

    def mint(cur, ds, owner):
        if state["identifier"]:
            return state["identifier"], False
        state["identifier"] = "fairdb:" + "ABCDEFGHIJKLMNOPQRST"
        state["minted"].append(ds)
        return state["identifier"], True

    monkeypatch.setattr(store, "load_view", load_view)
    monkeypatch.setattr(store, "mint_identifier", mint)
    monkeypatch.setattr(store, "load_identifier", lambda cur, ds, owner: state["identifier"])
    monkeypatch.setattr(store, "dataset_by_identifier",
                        lambda cur, ident, owner: 7 if (ident == state["identifier"] and owner == USER) else None)
    monkeypatch.setattr(store, "record_score", lambda cur, ds, owner, a: state["scores"].append(a))
    monkeypatch.setattr(store, "score_history", lambda cur, ds, owner, limit=20: [])
    monkeypatch.setattr(store, "latest_scores", lambda cur, owner, ids: {7: 61})
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    client.state, client.db = state, db
    return client
