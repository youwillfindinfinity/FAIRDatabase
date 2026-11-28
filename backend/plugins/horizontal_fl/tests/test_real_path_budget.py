"""The real submission path charges the INCREMENT of epsilon through the chain of budgets, and no budget means not allowed
(stub database; the crypto and the round store are replaced)."""
import os
import secrets
import uuid

import numpy as np
import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from plugins.horizontal_fl import db as fl_db, dp_round, routes as fl_routes
from src.auth import decorators

USER = str(uuid.uuid4())


class Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    commits = rollbacks = 0
    def cursor(self): return Cur()
    def commit(self): DB.commits += 1
    def rollback(self): DB.rollbacks += 1
    def close(self): pass


@pytest.fixture
def setup(monkeypatch):
    z = dp_round.central_noise_multiplier(3.0, 1e-5, 10)          # accounted at sensitivity 2C, as the task is created
    task = {"id": "t1", "created_by": USER, "dataset_id": 5, "simulation": True, "dp_clip_norm": 1.0, "dp_noise_mult": z,
            "dp_delta": 1e-5, "rounds_done": 4, "rounds_total": 10, "sim_n_clients": 1}
    seen = {"charges": [], "stored": []}
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    monkeypatch.setattr(fl_routes.fl_db, "get_task", lambda conn, tid: task)
    monkeypatch.setattr(fl_routes, "decrypt_weights", lambda payload, tid: np.zeros(4, dtype=np.float32))
    monkeypatch.setattr(fl_routes.fl_db, "get_round", lambda *a: {"aggregated_weights": None, "client_count": 0})
    monkeypatch.setattr(fl_routes.fl_db, "create_round", lambda *a: "r")
    monkeypatch.setattr(fl_routes.fl_db, "store_aggregated_weights", lambda conn, tid, n, w, eps, loss: seen["stored"].append(eps))
    monkeypatch.setattr(fl_routes.fl_db, "advance_task_round", lambda *a: None)
    monkeypatch.setattr(fl_routes.fl_db, "set_task_status", lambda *a: None)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
    return c, task, seen, monkeypatch


def post(c):
    return c.post("/fl/tasks/t1/rounds/5/gradients", json={"ciphertext": "x", "nonce": "y"})


def chain(remaining=5.0):
    return [{"dataset_id": 5, "total": 10.0, "spent": 10.0 - remaining, "remaining": remaining}]


def test_the_round_charges_the_increment_not_the_cumulative_epsilon(setup):
    c, task, seen, mp = setup
    mp.setattr(fl_routes.kgdpr, "lineage_budgets", lambda cur, ds, owner: chain())
    mp.setattr(fl_routes.kgdpr, "charge_budgets", lambda cur, ds, owner, amount: seen["charges"].append((ds, owner, amount)) or [5])
    assert post(c).status_code == 200
    z = task["dp_noise_mult"]
    assert seen["charges"] == [(5, USER, pytest.approx(dp_round.central_epsilon_increment(z, 1e-5, 5)))]
    assert seen["charges"][0][2] < dp_round.central_epsilon_after(z, 1e-5, 5) / 2          # not the cumulative value
    assert seen["stored"] == [pytest.approx(dp_round.central_epsilon_after(z, 1e-5, 5))]    # the round still SHOWS the composed epsilon
    assert post(c).get_json()["privacy_note"].startswith("Central noise")


def test_the_whole_run_charges_its_epsilon_once_not_about_seven_times(setup):
    c, task, seen, mp = setup
    z = task["dp_noise_mult"]
    total = sum(dp_round.central_epsilon_increment(z, 1e-5, r) for r in range(1, 11))
    assert total == pytest.approx(3.0, abs=1e-3)                                     # charging the cumulative value would be 6.9 times that
    assert sum(dp_round.central_epsilon_after(z, 1e-5, r) for r in range(1, 11)) / total > 6.5


def test_a_dataset_without_any_enrolled_budget_is_not_allowed(setup):
    c, task, seen, mp = setup
    mp.setattr(fl_routes.kgdpr, "lineage_budgets", lambda cur, ds, owner: [])
    r = post(c)
    assert r.status_code == 403 and "No privacy budget" in r.get_json()["error"] and not seen["stored"]


def test_a_chain_with_a_used_up_budget_is_refused_before_anything_is_decrypted(setup):
    c, task, seen, mp = setup
    mp.setattr(fl_routes.kgdpr, "lineage_budgets", lambda cur, ds, owner: chain(0.0))
    assert post(c).status_code == 403 and not seen["charges"]


def test_a_charge_that_does_not_fit_rolls_back_and_stores_nothing(setup):
    c, task, seen, mp = setup
    mp.setattr(fl_routes.kgdpr, "lineage_budgets", lambda cur, ds, owner: chain())
    mp.setattr(fl_routes.kgdpr, "charge_budgets", lambda cur, ds, owner, amount: None)
    DB.rollbacks = 0
    r = post(c)
    assert r.status_code == 403 and "exhausted" in r.get_json()["error"] and not seen["stored"] and DB.rollbacks >= 1


def test_a_task_without_a_dataset_is_not_charged_at_all(setup):
    c, task, seen, mp = setup
    task["dataset_id"] = None
    mp.setattr(fl_routes.kgdpr, "charge_budgets", lambda *a: pytest.fail("no dataset, no charge"))
    assert post(c).status_code == 200 and seen["stored"]


@pytest.mark.parametrize("arch", [{"hidden_dims": [10 ** 7]}, {"hidden_dims": [8] * 9}, {"input_dim": 10 ** 6}, {"output_dim": 10 ** 6}])
def test_a_model_size_beyond_the_bounds_is_refused_for_every_role_with_a_fixed_sentence(setup, arch):
    c, task, seen, mp = setup
    for role in ("curator", "admin"):
        mp.setattr(decorators, "_load_role", lambda uid, r=role: r)
        r = c.post("/fl/tasks", json={"dp_epsilon": 3.0, "rounds_total": 2, "model_arch": arch})
        assert r.status_code == 400 and "at most" in r.get_json()["error"], (role, arch)
