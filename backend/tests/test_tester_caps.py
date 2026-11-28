"""Demo resource caps for testers: rounds, simulated sites, model size, task count and
privacy budget (no database)."""
import copy
import json
import os
import secrets
import uuid

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from config import limiter
from src.auth import decorators

# Number of FL tasks the stub database reports for the caller, per table.
TASKS = {"_fd.fl_tasks": 0, "_fd.vfl_tasks": 0}
USER = {"id": None}


class _Cur:
    description = []

    def __init__(self):
        self._row = None

    def execute(self, sql="", params=None):
        sql = str(sql)
        self._row = None
        if "to_regclass" in sql:
            self._row = (params[0],)
        elif "count(*)" in sql:
            table = "_fd.fl_tasks" if "_fd.fl_tasks" in sql else "_fd.vfl_tasks"
            self._row = (TASKS[table],)
        elif "owner_id" in sql:
            self._row = (USER["id"],)

    def fetchall(self): return []
    def fetchone(self): return self._row
    def __enter__(self): return self
    def __exit__(self, *a): return False


class _DB:
    def cursor(self): return _Cur()
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


@pytest.fixture(scope="module")
def client():
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    return app.test_client()


@pytest.fixture(autouse=True)
def _stub_db(monkeypatch):
    import plugins.horizontal_fl.db as hdb
    import plugins.vertical_fl.db as vdb
    from kernel import dp_budget

    TASKS.update({"_fd.fl_tasks": 0, "_fd.vfl_tasks": 0})
    # This file posts hundreds of requests; the default per-IP limit is not under test.
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **kw: _DB())
    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    monkeypatch.setattr(hdb, "create_task", lambda *a, **kw: "task-h")
    monkeypatch.setattr(vdb, "create_task", lambda *a, **kw: "task-v")
    monkeypatch.setattr(dp_budget, "enroll_dataset", lambda *a, **kw: None)


def _login(client, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda _uid: role)
    USER["id"] = str(uuid.uuid4())
    with client.session_transaction() as s:
        s.clear()
        s["user"] = USER["id"]
        s["email"] = f"{role}@test.com"


def _post(client, monkeypatch, role, path, payload):
    _login(client, monkeypatch, role)
    if isinstance(payload, dict):
        return client.post(path, data=json.dumps(payload), content_type="application/json")
    return client.post(path, json=payload)


BASE = {"dp_epsilon": 1.0, "rounds_total": 10}


def _with(payload, dotted, value):
    out = copy.deepcopy(payload)
    target = out
    *parents, leaf = dotted.split(".")
    for p in parents:
        target = target.setdefault(p, {})
    target[leaf] = value
    return out


HFL, VFL = "/fl/tasks", "/vfl/tasks"
# (path, field, over-limit value, at-limit value)
CAPS = [
    (HFL, "rounds_total", 51, 50),
    (HFL, "sim_n_clients", 11, 10),
    (HFL, "model_arch.input_dim", 2001, 2000),
    (HFL, "model_arch.hidden_dims", [64, 513], [512, 512, 512, 512]),
    (HFL, "model_arch.hidden_dims", [8] * 5, [8] * 4),
    (HFL, "model_arch.output_dim", 101, 100),
    (HFL, "model_arch.n_samples", 100001, 100000),
    (HFL, "model_arch.local_epochs", 21, 20),
    (HFL, "model_arch.epochs", 21, 20),
    (HFL, "model_arch.batch_size", 10001, 10000),
    (VFL, "rounds_total", 51, 50),
    (VFL, "sim_n_clients", 11, 10),
    (VFL, "n_parties", 11, 10),
    (VFL, "n_tasks", 11, 10),
    (VFL, "task_types", ["binary"] * 11, ["binary"] * 10),
    (VFL, "task_types", ["multilabel_101"], ["multilabel_100"]),
    (VFL, "model_arch.input_dim", 2001, 2000),
    (VFL, "model_arch.embed_dim", 513, 512),
    (VFL, "model_arch.hidden_dim", 513, 512),
    (VFL, "model_arch.n_experts", 9, 8),
    (VFL, "model_arch.output_dim", 101, 100),
    (VFL, "model_arch.n_samples", 100001, 100000),
    (VFL, "model_arch.local_epochs", 21, 20),
    (VFL, "model_arch.batch_size", 10001, 10000),
    (VFL, "model_arch.feature_groups", [[0]] * 11, [[0]] * 10),
]
IDS = [f"{p}-{f}-{i}" for i, (p, f, _, _) in enumerate(CAPS)]


@pytest.mark.parametrize("path,field,over,at", CAPS, ids=IDS)
def test_tester_over_the_cap_is_rejected(client, monkeypatch, path, field, over, at):
    resp = _post(client, monkeypatch, "tester", path, _with(BASE, field, over))
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


@pytest.mark.parametrize("path,field,over,at", CAPS, ids=IDS)
def test_tester_at_the_cap_creates_the_task(client, monkeypatch, path, field, over, at):
    resp = _post(client, monkeypatch, "tester", path, _with(BASE, field, at))
    assert resp.status_code == 201, resp.get_data(as_text=True)


@pytest.mark.parametrize("path,field,over,at", CAPS, ids=IDS)
def test_curator_over_the_cap_is_not_refused_by_the_cap(client, monkeypatch, path, field, over, at):
    resp = _post(client, monkeypatch, "curator", path, _with(BASE, field, over))
    assert resp.status_code == 201, resp.get_data(as_text=True)


NUMERIC = [
    (HFL, "rounds_total", "51", "50"),
    (HFL, "sim_n_clients", "11", "10"),
    (HFL, "model_arch.input_dim", "2001", "2000"),
    (VFL, "rounds_total", "51", "50"),
    (VFL, "n_parties", "11", "10"),
    (VFL, "n_tasks", "11", "10"),
    (VFL, "model_arch.embed_dim", "513", "512"),
    (VFL, "model_arch.n_experts", "9", "8"),
]


@pytest.mark.parametrize("path,field,over,at", NUMERIC)
def test_tester_numeric_strings_are_coerced_then_capped(client, monkeypatch, path, field, over, at):
    assert _post(client, monkeypatch, "tester", path, _with(BASE, field, over)).status_code == 400
    assert _post(client, monkeypatch, "tester", path, _with(BASE, field, at)).status_code == 201


@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_float_is_truncated_like_the_route_does(client, monkeypatch, path):
    assert _post(client, monkeypatch, "tester", path, _with(BASE, "rounds_total", 50.9)).status_code == 201
    assert _post(client, monkeypatch, "tester", path, _with(BASE, "rounds_total", 51.9)).status_code == 400


NON_POSITIVE = [
    (p, f, v)
    for p, f in [
        (HFL, "rounds_total"), (HFL, "sim_n_clients"), (HFL, "model_arch.input_dim"),
        (HFL, "model_arch.output_dim"), (HFL, "model_arch.hidden_dims"),
        (VFL, "rounds_total"), (VFL, "sim_n_clients"), (VFL, "n_parties"), (VFL, "n_tasks"),
        (VFL, "model_arch.embed_dim"), (VFL, "model_arch.hidden_dim"),
        (VFL, "model_arch.n_experts"), (VFL, "model_arch.input_dim"), (VFL, "task_types"),
    ]
    for v in (0, -1)
]


def _bad(field, v):
    if field == "model_arch.hidden_dims":
        return [64, v]
    if field == "task_types":
        return [f"multilabel_{v}"]
    return v


@pytest.mark.parametrize("path,field,v", NON_POSITIVE)
def test_tester_non_positive_is_rejected(client, monkeypatch, path, field, v):
    resp = _post(client, monkeypatch, "tester", path, _with(BASE, field, _bad(field, v)))
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


@pytest.mark.parametrize("path", [HFL, VFL])
@pytest.mark.parametrize("value", ["abc", None, [1], float("nan"), float("inf")])
def test_unparseable_numbers_are_400_for_every_role(client, monkeypatch, path, value):
    for role in ("tester", "curator"):
        resp = _post(client, monkeypatch, role, path, _with(BASE, "rounds_total", value))
        assert resp.status_code == 400, (role, value)


@pytest.mark.parametrize("path", [HFL, VFL])
@pytest.mark.parametrize("arch", ["big", [1], {"hidden_dims": 64}, {"hidden_dims": "64"},
                                  {"input_dim": "x"}])
def test_tester_malformed_arch_is_rejected(client, monkeypatch, path, arch):
    resp = _post(client, monkeypatch, "tester", path, {**BASE, "model_arch": arch})
    assert resp.status_code == 400


def test_tester_malformed_task_types_are_rejected(client, monkeypatch):
    for tt in (["multilabel_x"], ["multilabel_"], [3], ["multilabel_2_3"]):
        resp = _post(client, monkeypatch, "tester", VFL, {**BASE, "task_types": tt})
        assert resp.status_code == 400, tt


# ── per-user task limit ────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_with_twenty_tasks_cannot_create_another(client, monkeypatch, path):
    TASKS["_fd.fl_tasks"] = 20
    resp = _post(client, monkeypatch, "tester", path, BASE)
    assert resp.status_code == 400
    assert "20" in resp.get_json()["error"]


@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_task_count_spans_both_tables(client, monkeypatch, path):
    TASKS.update({"_fd.fl_tasks": 12, "_fd.vfl_tasks": 8})
    assert _post(client, monkeypatch, "tester", path, BASE).status_code == 400


@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_with_nineteen_tasks_can_create_one(client, monkeypatch, path):
    TASKS.update({"_fd.fl_tasks": 10, "_fd.vfl_tasks": 9})
    assert _post(client, monkeypatch, "tester", path, BASE).status_code == 201


@pytest.mark.parametrize("path", [HFL, VFL])
def test_curator_is_not_limited_to_twenty_tasks(client, monkeypatch, path):
    TASKS["_fd.fl_tasks"] = 500
    assert _post(client, monkeypatch, "curator", path, BASE).status_code == 201


# ── privacy budget at dataset enrolment ────────────────────────────────────────

ENROLL = "/data/datasets/1/fl-enroll"


def test_tester_enrol_budget_over_twenty_is_rejected(client, monkeypatch):
    resp = _post(client, monkeypatch, "tester", ENROLL, {"total_budget": 20.5})
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


def test_tester_enrol_budget_at_twenty_succeeds(client, monkeypatch):
    assert _post(client, monkeypatch, "tester", ENROLL, {"total_budget": 20}).status_code == 200


def test_tester_enrol_budget_string_is_coerced_then_capped(client, monkeypatch):
    assert _post(client, monkeypatch, "tester", ENROLL, {"total_budget": "21"}).status_code == 400
    assert _post(client, monkeypatch, "tester", ENROLL, {"total_budget": "20"}).status_code == 200


def test_curator_enrol_budget_over_the_tester_cap_succeeds(client, monkeypatch):
    assert _post(client, monkeypatch, "curator", ENROLL, {"total_budget": 50}).status_code == 200


@pytest.mark.parametrize("role", ["tester", "curator", "admin"])
@pytest.mark.parametrize("raw", ['"abc"', "NaN", "Infinity", "-Infinity", "[1]", "null", "1" + "0" * 400], ids=["str", "nan", "inf", "ninf", "list", "null", "huge"])
def test_enrol_non_numeric_budget_is_400_for_every_role(client, monkeypatch, role, raw):
    _login(client, monkeypatch, role)
    resp = client.post(ENROLL, data='{"total_budget": %s}' % raw, content_type="application/json")
    assert resp.status_code == 400, (role, raw, resp.status_code)


# --- shape of model_arch values -------------------------------------------------------

BAD_GROUPS = {
    "nested": [[[0, 1]], [[2]], [[3]]],
    "dict-entry": [[{"a": 1}], [1], [2]],
    "string-entry": [["0"], [1], [2]],
    "float-entry": [[0.5], [1], [2]],
    "bool-entry": [[True], [1], [2]],
    "negative": [[-1], [1], [2]],
    "out-of-range": [[14], [1], [2]],
    "more-than-input-dim": [[0] * 15, [1], [2]],
    "fewer-than-n-parties": [[0, 1], [2, 3]],
}


@pytest.mark.parametrize("groups", list(BAD_GROUPS.values()), ids=list(BAD_GROUPS))
def test_tester_bad_feature_groups_are_rejected(client, monkeypatch, groups):
    resp = _post(client, monkeypatch, "tester", VFL,
                 _with(BASE, "model_arch.feature_groups", groups))
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


def test_tester_input_dim_bounds_the_feature_indices(client, monkeypatch):
    payload = _with(BASE, "model_arch.feature_groups", [[0], [1], [20]])
    assert _post(client, monkeypatch, "tester", VFL, payload).status_code == 400
    payload = _with(payload, "model_arch.input_dim", 21)
    assert _post(client, monkeypatch, "tester", VFL, payload).status_code == 201


def test_tester_valid_partition_is_created(client, monkeypatch):
    for groups in ([[0, 1, 2], [3, 4], [5, 6, 7]], [list(range(14))[:5], [5, 6], [7], [8, 9]]):
        resp = _post(client, monkeypatch, "tester", VFL,
                     _with(BASE, "model_arch.feature_groups", groups))
        assert resp.status_code == 201, resp.get_data(as_text=True)


def test_tester_fewer_groups_than_n_parties_depends_on_n_parties(client, monkeypatch):
    payload = _with(BASE, "model_arch.feature_groups", [[0, 1], [2, 3]])
    assert _post(client, monkeypatch, "tester", VFL, payload).status_code == 400
    assert _post(client, monkeypatch, "tester", VFL, _with(payload, "n_parties", 2)).status_code == 201


@pytest.mark.parametrize("dims", [["512"], [64.9], [True]], ids=["str", "float", "bool"])
@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_hidden_dims_must_be_real_ints(client, monkeypatch, path, dims):
    resp = _post(client, monkeypatch, "tester", path, _with(BASE, "model_arch.hidden_dims", dims))
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_model_arch_over_64_kb_is_rejected(client, monkeypatch, path):
    resp = _post(client, monkeypatch, "tester", path,
                 _with(BASE, "model_arch.note", "x" * 70_000))
    assert resp.status_code == 400
    assert "demo" in resp.get_json()["error"].lower()


@pytest.mark.parametrize("path", [HFL, VFL])
def test_tester_unknown_small_keys_are_allowed(client, monkeypatch, path):
    resp = _post(client, monkeypatch, "tester", path, _with(BASE, "model_arch.note", "hello"))
    assert resp.status_code == 201


CURATOR_PAYLOADS = [
    (VFL, "model_arch.feature_groups", g) for g in BAD_GROUPS.values()
] + [
    (p, "model_arch.hidden_dims", d) for p in (HFL, VFL) for d in (["512"], [64.9], [True])
] + [
    (p, "model_arch.note", "x" * 70_000) for p in (HFL, VFL)
]


@pytest.mark.parametrize("path,field,value", CURATOR_PAYLOADS)
def test_curator_is_not_refused_by_the_shape_checks(client, monkeypatch, path, field, value):
    resp = _post(client, monkeypatch, "curator", path, _with(BASE, field, value))
    assert resp.status_code == 201, resp.get_data(as_text=True)
