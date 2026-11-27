"""Fixtures only (the shared constants are in gdpr_helpers.py). The GDPR page tests: a logged-in curator who owns dataset 7 (Harbourview after Act 2), store stubs, events."""
import os
import secrets

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from config import limiter
from kernel import trace
from src.auth import decorators
from src.datasets.loader import CreatedDataset
from src.privacy import gdpr_routes, gdpr_store as store
from src.standardise import store as std_store
from gdpr_helpers import HEADER, PATIENT_COL, PATIENTS, ROWS, SOURCE, USER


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
    limiter.reset()                         # the in-memory counters are shared by the whole test run
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    db = DB()
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    state = {"assessment": None, "assessments": [], "created": [], "audit": [], "noise": [], "charges": [],
             "budget": None, "protection": None, "version": None}
    monkeypatch.setattr(store, "tables_ready", lambda cur: True)
    monkeypatch.setattr(store, "own_dataset", lambda cur, ds, user: SOURCE if ds == 7 and user == USER else
                        ({**SOURCE, "id": 99, "table_name": "p_p1", "main_table": "p"} if ds == 99 and user == USER else None))
    monkeypatch.setattr(store, "read", lambda cur, source, user: (PATIENT_COL, HEADER, PATIENTS, ROWS))
    monkeypatch.setattr(gdpr_routes, "assert_can_modify_dataset", lambda *a: None)
    monkeypatch.setattr(std_store, "version_row", lambda cur, ds: state["version"])
    monkeypatch.setattr(std_store, "list_datasets", lambda cur, user: [
        {"id": 7, "main_table": "t", "description": "d", "version_id": None, "versions": 0, "is_version": False}])
    monkeypatch.setattr(store, "latest_protections", lambda cur, owner, ids: {7: 99} if state["protection"] else {})
    monkeypatch.setattr(store, "last_assessment", lambda cur, ds, owner: state["assessment"])

    def save(cur, ds, owner, result, qi, sens, p29):
        state["assessments"].append((ds, result, list(qi), list(sens), p29))
        state["assessment"] = {"qi": list(qi), "sensitive": list(sens), "rows": result.rows, "classes": result.classes,
                               "k": result.k, "unique": result.unique, "at_risk": result.at_risk,
                               "k_target": result.k_target, "p29": p29, "histogram": result.histogram, "at": None}
    monkeypatch.setattr(store, "save_assessment", save)

    def create(cur, **kw):
        state["created"].append(kw)
        return CreatedDataset(dataset_id=99, table_name="p", chunk_tables=["p_p1"])
    monkeypatch.setattr(store, "create_protected", create)
    monkeypatch.setattr(store, "protection", lambda cur, ds, owner: state["protection"])
    monkeypatch.setattr(store, "lineage_budgets",
                        lambda cur, ds, owner: [{"dataset_id": 7, **state["budget"]}] if state["budget"] else [])

    def charge(cur, ds, owner, amount):
        b = state["budget"]
        if b is None:
            return []
        if amount > b["remaining"] + 1e-9:
            return None
        b["spent"] += amount
        b["remaining"] -= amount
        state["charges"].append(amount)
        return [7]
    monkeypatch.setattr(store, "charge_budgets", charge)
    monkeypatch.setattr(store, "existing_protection", lambda cur, ds, owner, plan, k, sensitive=(): next(
        (99 for c in state["created"] if c["plan"] == plan and c["k_target"] == k
         and sorted(c["sensitive"]) == sorted(sensitive)), None))
    monkeypatch.setattr(store, "save_noise_run", lambda cur, ds, owner, eps, cols, charged: state["noise"].append((ds, eps, cols, charged)))
    monkeypatch.setattr(gdpr_routes.audit, "record", lambda resource, actor, action, before=None, after=None:
                        state["audit"].append((resource, actor, action, after)))
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    client.state, client.db = state, db
    return client
