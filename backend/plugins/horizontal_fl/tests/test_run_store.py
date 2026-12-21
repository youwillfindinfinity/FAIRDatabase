"""The SQL of the run store and the background job, with a stub cursor (no database)."""
import json
import re
from pathlib import Path

import numpy as np
import pytest

from plugins.horizontal_fl import db as fl_db, runner, training as T

SQL = Path(__file__).resolve().parents[1] / "sql" / "002_runs.sql"


class Cur:
    """Answers by prefix; records every statement."""
    def __init__(self, answers=None):
        self.answers, self.sql, self.params, self.row, self.description = answers or {}, [], [], None, None

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.sql.append(s)
        self.params.append(params)
        self.row = next((r for p, r in self.answers.items() if s.startswith(p)), None)

    def fetchone(self): return self.row
    def fetchall(self): return []
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Conn:
    def __init__(self, cur): self.cur, self.commits, self.rollbacks = cur, 0, 0
    def cursor(self): return self.cur
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1


def test_the_sql_is_new_table_only_idempotent_row_rules_on_and_grants_nothing():
    text = SQL.read_text()
    code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("--"))
    assert re.findall(r"CREATE TABLE IF NOT EXISTS (\S+)", code) == ["_fd.fl_task_runs"]
    assert "ENABLE ROW LEVEL SECURITY" in code and "GRANT" not in code.upper() and "DROP" not in code.upper()
    assert "ON DELETE CASCADE" in code and "owner_id" in code and "ALTER TABLE _fd.fl_task_runs" in code
    assert not re.search(r"ALTER TABLE (?!_fd\.fl_task_runs)", code)                  # nothing existing is altered
    assert "stop_reason IN ('budget', 'diverged', 'error', 'stale')" in code


def test_the_plugin_applies_the_new_file_after_the_old_one():
    from plugins.horizontal_fl.plugin import PLUGIN
    assert list(PLUGIN.sql_migrations) == ["sql/001_schema.sql", "sql/002_runs.sql"]


def test_runs_ready_checks_each_right_on_its_own_joined_with_and():
    cur = Cur({"SELECT CASE": (True,)})
    assert fl_db.runs_ready(cur) is True
    assert cur.sql[0].count(" AND ") == 3 and "'SELECT,INSERT" not in cur.sql[0] and len(cur.params[0]) == 5
    assert fl_db.runs_ready(Cur({"SELECT CASE": (False,)})) is False and fl_db.runs_ready(Cur()) is False


def test_a_run_is_created_with_the_dataset_versions_and_read_back_only_by_its_owner():
    conn = Conn(Cur())
    fl_db.create_run(conn, "t1", "u1", [11, 12], {"input_dim": 7}, previous_task_id="t0")
    assert conn.commits == 1 and conn.cur.params[0] == ("t1", "u1", [11, 12], json.dumps({"input_dim": 7}), "t0")
    cur = Cur({"SELECT task_id": ("t1", "u1", [11], '{"a": 1}', '[]', None, None, None, 0, False, "now")})
    cur.description = [(c,) for c in ("task_id", "owner_id", "dataset_ids", "contract", "rounds", "results", "stop_reason",
                                      "previous_task_id", "announced_rounds", "finish_announced", "last_progress")]
    got = fl_db.get_run(Conn(cur), "t1", "u1")
    assert got["contract"] == {"a": 1} and got["rounds"] == [] and "owner_id = %s" in cur.sql[0] and cur.params[0] == ["t1", "u1"]
    assert fl_db.get_run(Conn(Cur()), "t1", "u1") is None


def test_announcements_are_claimed_once_the_old_counter_and_the_new_one_in_one_statement():
    cur = Cur({"WITH old": (2,), "UPDATE _fd.fl_task_runs SET finish_announced": ("t1",)})
    first, last, finish = fl_db.claim_announcements(Conn(cur), "t1", 5, True)
    assert (first, last, finish) == (3, 5, True) and "FOR UPDATE" in cur.sql[0] and "old.announced_rounds < %s" in cur.sql[0]
    again = fl_db.claim_announcements(Conn(Cur()), "t1", 5, True)          # nothing to claim: another poll got there first
    assert again == (6, 5, False) and again[0] > again[1]


def test_a_stale_run_is_marked_failed_with_a_reason():
    cur = Cur({"UPDATE _fd.fl_tasks SET status = 'failed'": ("t1",)})
    assert fl_db.mark_stale(Conn(cur), "t1", 600) is True and any("'stale'" in s for s in cur.sql)
    assert fl_db.mark_stale(Conn(Cur()), "t1", 600) is False


def test_the_page_finds_the_latest_run_the_latest_completed_run_with_a_target_and_what_is_still_to_announce():
    cols = ("task_id", "owner_id", "dataset_ids", "contract", "rounds", "results", "stop_reason", "previous_task_id", "announced_rounds",
            "finish_announced", "last_progress")
    row = ("t1", "u1", [1], '{"target": {"concept": "x"}}', '[]', None, None, None, 0, False, "now")
    cur = Cur({"SELECT task_id": row, "SELECT r.task_id, owner_id": row})
    cur.description = [(c,) for c in cols]
    got = fl_db.latest_run(Conn(cur), "u1")
    assert got["task_id"] == "t1" and "ORDER BY created_at DESC LIMIT 1" in cur.sql[0] and cur.params[0] == ("u1",) and got["contract"]["target"]["concept"] == "x"
    assert fl_db.latest_run(Conn(Cur()), "u1") is None
    cur2 = Cur({"SELECT r.task_id": row})
    cur2.description = [(c,) for c in cols]
    assert fl_db.latest_completed_run(Conn(cur2), "u1", "x")["task_id"] == "t1"
    assert "t.status = 'completed'" in cur2.sql[0] and "r.owner_id = %s" in cur2.sql[0] and cur2.params[0] == ("u1", "x")
    assert fl_db.latest_completed_run(Conn(Cur()), "u1", "x") is None
    seen = Cur()
    assert fl_db.runs_to_announce(Conn(seen), "u1") == [] and "announced_rounds < jsonb_array_length(r.rounds)" in seen.sql[0] and "r.owner_id = %s" in seen.sql[0]


def test_a_pending_run_that_never_started_is_marked_stale_too_and_a_task_that_never_started_can_be_deleted():
    cur = Cur({"UPDATE _fd.fl_tasks SET status = 'failed'": ("t1",)})
    assert fl_db.mark_stale(Conn(cur), "t1", 600) is True and "status IN ('pending', 'running')" in cur.sql[0]
    cur = Cur()
    conn = Conn(cur)
    fl_db.delete_task(conn, "t9")
    assert cur.sql[0] == "DELETE FROM _fd.fl_tasks WHERE id = %s" and cur.params[0] == ("t9",) and conn.commits == 1


def test_the_task_list_of_a_user_is_their_own_and_an_admin_adds_only_tasks_bound_to_no_dataset():
    cur = Cur({"SELECT to_regclass": ("_fd.fl_task_runs",)})
    assert fl_db.visible_filter(cur, "curator", "u1") == ("created_by = %s", ("u1",))
    where, params = fl_db.visible_filter(cur, "admin", "u1")
    assert "dataset_id IS NULL AND NOT EXISTS" in where and params == ("u1",)
    where2, _ = fl_db.visible_filter(Cur({"SELECT to_regclass": (None,)}), "admin", "u1")
    assert where2 == "(created_by = %s OR dataset_id IS NULL)"


# ---- the job ------------------------------------------------------------------------------------------------------

def sites(n=3, rows=160):
    rng = np.random.default_rng(0)
    out = []
    for i in range(n):
        X = rng.standard_normal((rows, 3)).astype(np.float32)
        y = (X @ np.array([1.0, -1.0, 0.5]) + rng.normal(0, 0.3, rows)).astype(np.float32)
        out.append(T.SiteData(f"S{i}", X[:128], y[:128], X[128:], y[128:]))
    return out


def spec(**kw):
    base = {"task_id": "t1", "owner_id": "u1", "charge_ids": [11, 12, 13], "sites": sites(),
            "site_datasets": [11, 12, 13], "settings": T.Settings(rounds=4), "target_scale": 1.0}
    base.update(kw)
    return base


@pytest.fixture
def job(monkeypatch):
    log = {"charges": [], "status": [], "finish": [], "rounds": 0}

    class JobCur(Cur):
        def execute(self, sql, params=()):
            super().execute(sql, params)
            if sql.lstrip().startswith("INSERT INTO _fd.fl_rounds"):
                log["rounds"] += 1
    conn = Conn(JobCur())
    log["task_status"] = "running"
    monkeypatch.setattr(runner.fl_db, "get_task", lambda c, t: {"status": log["task_status"]})
    monkeypatch.setattr(runner.fl_db, "set_task_status", lambda c, t, s: log["status"].append(s))
    monkeypatch.setattr(runner.fl_db, "finish_run", lambda c, t, r, reason=None: log["finish"].append((r, reason)))
    return conn, log, monkeypatch


def test_each_round_is_charged_to_every_site_then_stored_in_the_same_transaction_then_committed(job):
    conn, log, mp = job
    mp.setattr(runner.kfl, "charge_round", lambda cur, ids, owner, amount: log["charges"].append((tuple(ids), owner, amount)) or True)
    runner.run_job(conn, spec())
    assert len(log["charges"]) == 4 and all(c[0] == (11, 12, 13) and c[1] == "u1" and len(c[2]) == 3 and min(c[2]) > 0 for c in log["charges"])
    assert log["rounds"] == 4 and conn.commits == 5 and conn.rollbacks == 0
    assert log["status"] == ["running", "completed"] and log["finish"][0][1] is None and "final" in log["finish"][0][0]
    assert "rounds" not in log["finish"][0][0] and "weights" not in log["finish"][0][0]          # no weights in the results


def test_simulated_sites_of_one_dataset_share_one_chain_that_pays_the_largest_of_their_amounts(job):
    conn, log, mp = job
    mp.setattr(runner.kfl, "charge_round", lambda cur, ids, owner, amount: log["charges"].append((tuple(ids), amount)) or True)
    sp = spec(charge_ids=[11, 12], site_datasets=[11, 11, 12])
    runner.run_job(conn, sp)
    ids, per = log["charges"][0]
    assert ids == (11, 12) and len(per) == 2 and per[0] > 0 and per[1] > 0
    first_round = T.plan([len(s.y) for s in sp["sites"]], sp["settings"])["cumulative"]
    assert per[0] == pytest.approx(max(first_round[0][0], first_round[1][0]))


def test_the_noise_is_calibrated_in_the_job_and_recorded_on_the_task(job):
    conn, log, mp = job
    mp.setattr(runner.kfl, "charge_round", lambda cur, ids, owner, amount: True)
    seen = []
    mp.setattr(runner.fl_db, "set_task_noise", lambda c, t, z: seen.append((t, z)))
    runner.run_job(conn, spec())
    assert len(seen) == 1 and seen[0][0] == "t1" and 1.0 < seen[0][1] < 3.0                  # the largest of the hospitals' multipliers


def test_a_calibration_that_fails_ends_the_run_with_its_sentence_before_any_charge_or_round(job, caplog):
    conn, log, mp = job
    mp.setattr(runner.kfl, "charge_round", lambda *a: log["charges"].append(1) or True)
    small = spec(sites=[T.SiteData("tiny", np.zeros((50, 3)), np.zeros(50), np.zeros((10, 3)), np.zeros(10))] * 2)
    with caplog.at_level("ERROR"):
        runner.run_job(conn, small)
    assert log["charges"] == [] and log["rounds"] == 0 and log["status"] == ["running", "failed"]
    results, reason = log["finish"][0]
    assert reason == "error" and results == {"error": "A site needs at least 100 training patients to take part."}
    assert "CalibrationError" in caplog.text


def test_a_refused_charge_rolls_back_stops_the_run_and_keeps_the_rounds_already_stored(job):
    conn, log, mp = job
    n = {"i": 0}

    def charge(cur, ids, owner, amount):
        n["i"] += 1
        return n["i"] < 3
    mp.setattr(runner.kfl, "charge_round", charge)
    runner.run_job(conn, spec())
    assert log["rounds"] == 2 and conn.rollbacks >= 1 and log["status"] == ["running", "stopped"] and log["finish"][0][1] == "budget"


def test_an_error_is_recorded_as_failed_with_the_class_only_in_the_log(job, caplog):
    conn, log, mp = job

    def boom(*a, **k):
        raise RuntimeError("row ('Ada', 3.5) typed-secret")
    mp.setattr(runner.training, "run", boom)
    with caplog.at_level("ERROR"):
        runner.run_job(conn, spec())
    assert log["status"] == ["running", "failed"] and log["finish"] == [(None, "error")]
    assert "RuntimeError" in caplog.text and "typed-secret" not in caplog.text and "Ada" not in caplog.text


def test_sites_sharing_a_chain_pay_the_largest_cumulative_epsilon_in_total_and_a_second_run_fits_in_a_budget_of_20(job):
    conn, log, mp = job
    rng = np.random.default_rng(1)

    def site(n):
        X = rng.standard_normal((n, 3)).astype(np.float32)
        return T.SiteData(f"S{n}", X, (X @ np.array([1.0, -1.0, 0.5])).astype(np.float32), X[:20], (X @ np.array([1.0, -1.0, 0.5]))[:20])
    sp = spec(sites=[site(400), site(500)], charge_ids=[11], site_datasets=[11, 11], settings=T.Settings(rounds=10, epsilon=10.0))
    mp.setattr(runner.kfl, "charge_round", lambda cur, ids, owner, amount: log["charges"].append(list(amount)) or True)
    runner.run_job(conn, sp)
    paid = sum(a[0] for a in log["charges"])
    cum = T.plan([400, 500], sp["settings"])["cumulative"]
    assert len(log["charges"]) == 10 and paid <= 10.0 + 1e-9 and paid == pytest.approx(max(c[-1] for c in cum), abs=1e-9)
    assert sum(max(c[i] - (c[i - 1] if i else 0.0) for c in cum) for i in range(10)) > 10.0 + 1e-6      # the old rule overshot
    conn.cur.sql.clear()
    # what the run reports is what the chain paid
    assert log["finish"][0][0]["final"]["federated"]["epsilon_total"] == pytest.approx(paid, abs=1e-9)
    # a second run of epsilon 10 on a budget of 20 is not refused up front (10 spent, 10 left)
    from src.fl import budget
    from src.privacy import gdpr_store
    mp.setattr(gdpr_store, "lineage_budgets", lambda cur, ds, owner: [{"dataset_id": 1, "total": 20.0, "spent": paid, "remaining": 20.0 - paid}])
    assert budget.problems(None, [11], "u1", 10.0) == []


def test_a_cancelled_task_stops_the_job_before_the_next_charge_and_its_status_is_left_alone(job):
    conn, log, mp = job

    def charge(cur, ids, owner, amount):
        log["charges"].append(1)
        log["task_status"] = "failed"                      # cancelled (or marked stale) while the first round runs
        return True
    mp.setattr(runner.kfl, "charge_round", charge)
    runner.run_job(conn, spec())
    assert len(log["charges"]) == 1 and log["rounds"] == 1 and log["status"] == ["running"] and log["finish"] == []
