"""The dataset-training routes: contract check, enrolling, starting, progress and events; owner scoping; caps (stub database)."""
import json

import numpy as np
import pytest

from fl_helpers import SITES, TARGET, TODAY, USER, contract_for, standardised
from kernel import jobs, trace
from plugins.horizontal_fl import db as fl_db, routes as fl_routes, train_routes as tr
from src.auth import decorators
from src.fl import sites as fs


@pytest.fixture
def api(ctx, monkeypatch):
    """The stub database, fake store functions and a recorder for the started job."""
    state = {"specs": [], "runs": {}, "tasks": {}, "enrolled": [], "events": [], "claims": {}, "status": {}}
    sites = []
    for i, n in enumerate(SITES[:3]):
        h, rows, d = standardised(n)
        sites.append({"dataset_id": 100 + i, "std_id": 10 + i, "kind": "standardised", "label": f"site{i}", "header": h, "rows": rows,
                      "dictionary": d})
    state["sites"] = sites
    monkeypatch.setattr(tr.kfl, "prepare", lambda cur, ids, owner, target, **k: fs.build_from_sites(sites, target, today=TODAY))
    monkeypatch.setattr(tr.kfl, "resolve", lambda cur, ds, owner: sites[0])
    monkeypatch.setattr(tr.kfl, "locate", lambda cur, ds, owner: {"std_id": ds + 1000} if ds < 50 else (_ for _ in ()).throw(fs.SiteProblem("A chosen dataset was not found.")))
    monkeypatch.setattr(tr.kfl, "problems", lambda cur, ids, owner, needed: state.setdefault("needed", []).append(needed) or state.get("problems", []))
    monkeypatch.setattr(tr.dpsgd, "calibrate_site", lambda *a, **k: pytest.fail("a request must not calibrate"))
    monkeypatch.setattr(tr.fl_db, "runs_ready", lambda cur: True)
    monkeypatch.setattr(tr.fl_db, "latest_completed_run", lambda conn, owner, target: state.get("last"))
    monkeypatch.setattr(tr.fl_db, "latest_run", lambda conn, owner: state.get("latest"))
    monkeypatch.setattr(tr.fl_db, "delete_task", lambda conn, tid: state.setdefault("deleted", []).append(tid))
    monkeypatch.setattr(tr.fl_db, "get_run", lambda conn, tid, owner=None: state.get("known", {}).get(tid))
    monkeypatch.setattr(tr.kfl, "lineages", lambda cur, owner: [{"id": 1, "name": "a", "reads": "standardised", "ready": True},
                                                                  {"id": 2, "name": "b", "reads": "original", "ready": False}])
    monkeypatch.setattr(tr.fl_db, "create_task", lambda conn, **kw: state["tasks"].setdefault("t1", dict(kw, id="t1")) and "t1")
    monkeypatch.setattr(tr.fl_db, "create_run", lambda conn, tid, owner, ids, contract, previous=None: state["runs"].update({tid: {"owner": owner, "ids": ids, "prev": previous}}))
    monkeypatch.setattr(tr.fl_db, "set_task_status", lambda c, t, s: state["status"].update({t: s}))
    monkeypatch.setattr(tr.dp_budget, "enroll_dataset", lambda conn, ds, total: state["enrolled"].append((ds, total)))
    monkeypatch.setattr(tr.jobs, "start", lambda owner, fn, spec: state["specs"].append((owner, spec)) or state.get("starts", True))
    monkeypatch.setattr(tr.jobs, "announce", lambda db, owner: None)
    monkeypatch.setattr(tr.jobs, "running", lambda owner: state.get("busy", False))
    trace.add_listener(state["events"].append)
    yield ctx, state
    trace.remove_listener(state["events"].append)


def post(c, path, **body):
    return c.post(path, json=body)


def test_the_contract_check_returns_the_contract_and_emits_counts_only(api):
    c, st = api
    r = post(c, "/fl/train/contract", dataset_ids=[1, 2, 3], target_concept=TARGET)
    body = r.get_json()
    assert r.status_code == 200 and body["contract"]["input_dim"] == 7 and [s["kind"] for s in body["sites"]] == ["standardised"] * 3
    ev = next(e for e in st["events"] if e.event == "fl.contract_checked")
    tech = dict(ev.technical)
    drawer = json.loads(tech.pop("contract"))
    assert tech == {"sites": 3, "inputs": 5, "left_out": 2, "sites_ok": 3, "sites_imputed": 0, "sites_left_out": 0, "sites_too_small": 0, "input_dim": 7}
    assert all(type(v) is int for v in tech.values()) and "pfoa" not in ev.plain and ev.pillar == "fl" and ev.data_fields == ("contract",)
    assert all(not ({"mean", "std", "n"} & set(e)) for e in drawer["inputs"])           # the shared statistics are not in the drawer


def test_an_unstandardised_dataset_stops_the_check_with_the_tip_and_the_link(api, monkeypatch):
    c, st = api

    def refuse(cur, ids, owner, target, **k):
        raise fs.NotStandardised(7)
    monkeypatch.setattr(tr.kfl, "prepare", refuse)
    r = post(c, "/fl/train/contract", dataset_ids=[7, 8], target_concept=TARGET)
    body = r.get_json()
    assert r.status_code == 400 and body["tip"] is True and "Standardise" in body["error"] and body["standardise_dataset_id"] == 7
    assert body["standardise_url"] == "/standardise/7/map" and not [e for e in st["events"] if e.event == "fl.contract_checked"]


def test_bad_requests_say_what_is_wrong_in_a_fixed_sentence(api):
    c, st = api
    assert post(c, "/fl/train/contract", dataset_ids="x", target_concept=TARGET).status_code == 400
    assert post(c, "/fl/train/contract", dataset_ids=[1, 2]).get_json()["error"] == "Choose a target."
    assert post(c, "/fl/train/contract", dataset_ids=[True], target_concept=TARGET).status_code == 400
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, epsilon=11).get_json()["error"].startswith("epsilon must be")
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, rounds="nan").status_code == 400


def test_starting_creates_the_task_the_run_and_one_background_job_with_the_sites_encoded(api):
    c, st = api
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    body = r.get_json()
    assert r.status_code == 202 and body["task_id"] == "t1" and body["sites"] == 3 and body["rounds"] == 10 and body["epsilon"] <= 10.0
    (owner, spec), = st["specs"]
    assert owner == USER and spec["charge_ids"] == [100, 101, 102] and spec["site_datasets"] == [100, 101, 102] and len(spec["sites"]) == 3
    assert spec["sites"][0].X.shape == (320, 7) and spec["sites"][0].Xt.shape == (80, 7)               # trained on 80%, scored on the held-out 20%
    assert spec["settings"].clip == 0.5 and spec["settings"].lr == 0.1 and "plan" not in spec          # the noise is calibrated in the job
    assert body["epsilon"] == 10.0 and "noise_multiplier" not in body and st["tasks"]["t1"]["algorithm"] == "dpsgd" and st["tasks"]["t1"]["dp_noise_mult"] is None
    assert st["needed"] == [10.0]                                                      # the pre-check: every chain has the chosen epsilon left
    task = st["tasks"]["t1"]
    assert task["model_arch"]["input_dim"] == 7 and task["model_arch"]["contract"]["target"]["concept"] == TARGET
    assert task["created_by"] == USER and task["simulation"] is True and st["runs"]["t1"]["ids"] == [100, 101, 102]


def test_only_the_rounds_and_epsilon_can_be_set_the_fixed_defaults_are_not_the_users_to_tune(api):
    c, st = api
    post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, rounds=4, epsilon=3, clip=9.0, lr=5.0, batch=3, local_steps=99)
    s = st["specs"][0][1]["settings"]
    assert (s.rounds, s.epsilon, s.clip, s.lr, s.batch, s.local_steps) == (4, 3.0, 0.5, 0.1, 32, 10)


def test_an_earlier_run_on_other_sites_is_the_default_comparison_and_a_foreign_or_malformed_one_is_refused(api):
    c, st = api
    st["last"] = {"task_id": "11111111-1111-1111-1111-111111111111", "dataset_ids": [100, 101]}
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET).get_json()["previous_task_id"] == st["last"]["task_id"]
    st["last"]["dataset_ids"] = [100, 101, 102]                                     # the same sites: nothing to compare
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET).get_json()["previous_task_id"] is None
    st["last"]["dataset_ids"] = [100, 101]
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, compare=False).get_json()["previous_task_id"] is None
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, previous_task_id="not-a-uuid")
    assert r.status_code == 400 and r.get_json()["error"] == tr.BAD_PREVIOUS
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, previous_task_id="22222222-2222-2222-2222-222222222222")
    assert r.status_code == 400 and r.get_json()["error"] == tr.BAD_PREVIOUS                    # not found for this owner
    st["known"] = {"22222222-2222-2222-2222-222222222222": {"owner_id": USER}}
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET,
                previous_task_id="22222222-2222-2222-2222-222222222222").status_code == 202


def test_a_job_that_cannot_start_removes_the_task_and_the_row_it_just_made_so_the_tester_cap_does_not_count_it(api):
    c, st = api
    st["starts"] = False
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 429 and r.get_json()["error"] == tr.BUSY and st["deleted"] == ["t1"]


def test_a_tester_cannot_make_more_tasks_than_the_demo_allows(api, monkeypatch):
    c, st = api
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "tester")
    monkeypatch.setattr(tr, "tester_task_limit_error", lambda role, db, owner: "Demo limit: 5 tasks.")
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 400 and "Demo limit" in r.get_json()["error"] and not st["specs"] and not st["tasks"]


def test_an_exception_of_another_kind_is_answered_with_one_generic_sentence_and_logged_by_class_only(api, monkeypatch, caplog):
    c, st = api

    def boom(*a, **k):
        raise ValueError("could not convert string to float: 'Ada Lovelace'")        # what a text value in a number column raises
    monkeypatch.setattr(tr.kfl, "prepare", boom)
    with caplog.at_level("ERROR"):
        for path in ("/fl/train/contract", "/fl/train/start"):
            r = post(c, path, dataset_ids=[1, 2, 3], target_concept=TARGET)
            assert r.status_code == 500 and r.get_json()["error"] == tr.GENERIC and "Ada" not in r.get_data(as_text=True)
    assert "ValueError" in caplog.text and "Ada" not in caplog.text


def test_a_site_with_too_few_training_patients_is_refused_with_a_fixed_sentence_and_nothing_starts(api, monkeypatch):
    c, st = api
    small = [dict(s, rows=s["rows"][:100]) for s in st["sites"]]                       # 80 training patients each
    monkeypatch.setattr(tr.kfl, "prepare", lambda cur, ids, owner, target, **k: fs.build_from_sites(small, target, today=TODAY))
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 400 and not st["specs"] and not st["tasks"]
    assert r.get_json()["error"] == tr.too_small_error(["site0", "site1", "site2"]) and r.get_json()["error"].startswith(tr.TOO_SMALL)


def test_the_refusal_names_only_the_sites_that_are_too_small_and_the_contract_check_reports_them_as_not_usable(api, monkeypatch):
    c, st = api
    mixed = [st["sites"][0], st["sites"][1], dict(st["sites"][2], rows=st["sites"][2]["rows"][:120])]       # 96 training patients
    monkeypatch.setattr(tr.kfl, "prepare", lambda cur, ids, owner, target, **k: fs.build_from_sites(mixed, target, today=TODAY))
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 400 and r.get_json()["error"] == tr.too_small_error(["site2"]) and r.get_json()["too_small"] == ["site2"]
    assert "site0" not in r.get_json()["error"] and not st["specs"] and not st["tasks"]
    body = post(c, "/fl/train/contract", dataset_ids=[1, 2, 3], target_concept=TARGET).get_json()
    assert [s["status"] for s in body["contract"]["sites"]] == ["ok", "ok", "too_small"]
    assert body["contract"]["sites"][2]["why"] == "fewer than 100 patients to train on"
    ev = next(e for e in st["events"] if e.event == "fl.contract_checked")
    assert ev.technical["sites_ok"] == 2 and "2 of 3 sites can take part" in ev.plain
    assert ev.technical["sites_too_small"] == 1 and ev.plain.endswith("; 1 site too small to train on.")


def test_a_chain_without_budget_stops_the_start_with_the_sentence_and_starts_nothing(api):
    c, st = api
    st["problems"] = ["Site 2: No privacy budget is set for this data."]
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 400 and r.get_json()["budget"] is True and "No privacy budget" in r.get_json()["error"]
    assert not st["specs"] and not st["tasks"]


def test_a_second_run_while_one_is_running_is_refused_and_a_lone_site_is_refused(api, monkeypatch):
    c, st = api
    st["busy"] = True
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET).status_code == 429 and not st["specs"]
    st["busy"] = False
    monkeypatch.setattr(tr.kfl, "prepare", lambda cur, ids, owner, target, **k: fs.build_from_sites(st["sites"][:1], target, today=TODAY))
    r = post(c, "/fl/train/start", dataset_ids=[1], target_concept=TARGET)
    assert r.status_code == 400 and r.get_json()["error"] == tr.ONE_SITE


def test_the_demo_caps_apply_to_testers(api, monkeypatch):
    c, st = api
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "tester")
    monkeypatch.setattr(tr, "tester_task_limit_error", lambda role, db, owner: None)
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, rounds=41)
    assert r.status_code == 400 and "between 1 and 40" in r.get_json()["error"] and not st["specs"]         # the run-length cap (calibration time) is below the tester's 50
    assert tr.MAX_ROUNDS == 40 and post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET, rounds=40).status_code == 202
    assert post(c, "/fl/train/enrol", dataset_ids=[1, 2], total_budget=21).status_code == 400
    ok = post(c, "/fl/train/enrol", dataset_ids=[1, 2], total_budget=20)
    assert ok.status_code == 200 and st["enrolled"] == [(1001, 20.0), (1002, 20.0)]


def test_enrolling_names_the_standardised_version_and_refuses_another_users_dataset(api):
    c, st = api
    assert post(c, "/fl/train/enrol", dataset_ids=[1], total_budget=0).status_code == 400
    r = post(c, "/fl/train/enrol", dataset_ids=[999], total_budget=20)
    assert r.status_code == 400 and "not found" in r.get_json()["error"] and not st["enrolled"]


def test_the_start_needs_a_signed_in_role_that_may_train(api, monkeypatch):
    c, st = api
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "visualizer")
    assert post(c, "/fl/train/start", dataset_ids=[1], target_concept=TARGET).status_code == 403
    anon = c.application.test_client()
    assert anon.post("/fl/train/contract", json={}).status_code in (302, 401)


# ---- progress and events ---------------------------------------------------------------------------------------

def rounds(n):
    return [{"round": i, "epsilon_round": 1.0, "epsilon_total": float(i), "clip_norm": 0.5, "noise_multiplier": 1.67, "noise_multiplier_min": 1.2, "sigma": 0.835, "sigma_min": 0.6,
             "sampling_rate": 0.1, "batch": 32, "local_steps": 10, "rmse": 0.34, "r2": 0.1, "sites": 3} for i in range(1, n + 1)]


@pytest.fixture
def progress(api, monkeypatch):
    c, st = api
    contract = contract_for(SITES[:3])
    task = {"id": "t1", "status": "running", "rounds_total": 10, "rounds_done": 3, "created_by": USER, "dp_epsilon": 10.0, "dp_delta": 1e-5,
            "dp_clip_norm": 0.1, "dp_noise_mult": 1.67}
    run = {"task_id": "t1", "owner_id": USER, "dataset_ids": [100, 101, 102], "contract": contract, "rounds": rounds(3), "results": None,
           "stop_reason": None, "previous_task_id": None, "announced_rounds": 0, "finish_announced": False}
    st.update(task=task, run=run, announced=0, finish_claimed=False)

    def claim(conn, tid, seen, finished):
        first = st["announced"] + 1
        if seen > st["announced"]:
            st["announced"] = seen
        fin = finished and not st["finish_claimed"]
        st["finish_claimed"] = st["finish_claimed"] or finished
        return first, seen, fin
    monkeypatch.setattr(tr.fl_db, "get_task", lambda conn, tid: dict(st["task"]))
    monkeypatch.setattr(fl_routes.fl_db, "get_task", lambda conn, tid: dict(st["task"]))
    monkeypatch.setattr(tr.fl_db, "get_run", lambda conn, tid, owner=None: dict(st["run"]) if tid == "t1" or tid in st.get("others", {}) else None)
    monkeypatch.setattr(tr.fl_db, "mark_stale", lambda conn, tid, secs: False)
    monkeypatch.setattr(tr.fl_db, "claim_announcements", claim)
    return c, st


def test_each_new_round_is_announced_once_with_its_clip_noise_and_epsilon(progress):
    c, st = progress
    body = c.get("/fl/tasks/t1/progress").get_json()
    assert body["status"] == "running" and len(body["rounds"]) == 3 and body["dp"]["noise_multiplier"] == 1.67
    ev = [e for e in st["events"] if e.event == "fl.round_finished"]
    assert [e.technical["round"] for e in ev] == [1, 2, 3]
    assert ev[0].technical == {"task_id": "t1", "round": 1, "rounds": 10, "clip_norm": 0.5, "noise_multiplier": 1.67, "noise_multiplier_min": 1.2, "sigma": 0.835,
                               "sampling_rate": 0.1, "batch": 32, "local_steps": 10, "epsilon_round": 1.0, "epsilon_total": 1.0,
                               "rmse": 0.34, "r2": 0.1}
    assert "at the hospital" in ev[0].plain and "replace-one" in ev[0].plain
    st["events"].clear()
    c.get("/fl/tasks/t1/progress")                                           # the same poll again: nothing new
    assert not st["events"]
    st["run"]["rounds"] = rounds(5)
    c.get("/fl/tasks/t1/progress")
    assert [e.technical["round"] for e in st["events"] if e.event == "fl.round_finished"] == [4, 5]


def test_a_round_without_rmse_and_r2_is_announced_without_them_never_as_zero(progress):
    c, st = progress
    st["run"]["rounds"] = [{k: v for k, v in e.items() if k not in ("rmse", "r2")} for e in rounds(2)]
    c.get("/fl/tasks/t1/progress")
    ev = [e for e in st["events"] if e.event == "fl.round_finished"]
    assert len(ev) == 2 and all("rmse" not in e.technical and "r2" not in e.technical for e in ev)


def test_the_end_is_announced_once_with_the_sites_that_took_part_and_the_epsilon_spent(progress):
    c, st = progress
    st["task"]["status"] = "completed"
    st["run"]["rounds"] = rounds(10)
    c.get("/fl/tasks/t1/progress")
    fin = [e for e in st["events"] if e.event == "fl.training_finished"]
    assert len(fin) == 1 and fin[0].technical == {"task_id": "t1", "dataset_id": 100, "kind": "horizontal", "status": "completed",
                                                  "sites": 3, "rounds": 10, "epsilon_spent": 10.0}
    st["events"].clear()
    c.get("/fl/tasks/t1/progress")
    assert not [e for e in st["events"] if e.event == "fl.training_finished"]


def test_a_run_with_an_earlier_run_and_more_sites_also_announces_that_a_site_joined(progress):
    c, st = progress
    prev_contract = dict(st["run"]["contract"], sites=st["run"]["contract"]["sites"][:2])
    st["others"] = {"t0": {}}
    st["task"]["status"] = "completed"
    st["run"].update(rounds=rounds(10), previous_task_id="t0")
    import plugins.horizontal_fl.train_routes as mod
    orig = mod.fl_db.get_run
    mod.fl_db.get_run = lambda conn, tid, owner=None: ({"contract": prev_contract, "results": {"final": {}}, "rounds": []} if tid == "t0" else orig(conn, tid, owner))
    try:
        body = c.get("/fl/tasks/t1/progress").get_json()
    finally:
        mod.fl_db.get_run = orig
    assert [e.technical for e in st["events"] if e.event == "fl.site_added"] == [{"task_id": "t1", "sites": 3}]
    assert body["previous"]["sites"] == 2 and body["previous"]["results"] == {"final": {}}


def test_a_task_made_from_datasets_is_its_owners_alone_an_admin_included_while_a_legacy_task_keeps_the_admin_access(progress, monkeypatch):
    c, st = progress
    st["task"]["created_by"], st["run"]["owner_id"], st["task"]["dataset_id"] = "someone-else", "someone-else", 100
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    assert c.get("/fl/tasks/t1/progress").status_code == 403
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    assert c.get("/fl/tasks/t1/progress").status_code == 403 and not st["events"]            # bound to datasets: the owner's data
    for path in ("/fl/tasks/t1", "/fl/tasks/t1/rounds/1/status"):
        assert c.get(path).status_code in (403, 404, 405)
    monkeypatch.setattr(fl_routes.fl_db, "has_run", lambda conn, tid: False)
    st["task"]["dataset_id"] = None
    st["run"]["owner_id"] = "someone-else"
    assert c.get("/fl/tasks/t1/progress").status_code == 200 and not st["events"]            # a legacy task: admin access, nothing announced


def test_an_admin_cannot_submit_gradients_to_a_dataset_bound_task_they_do_not_own_but_keeps_the_legacy_access(progress, monkeypatch):
    c, st = progress
    st["task"].update(created_by="someone-else", dataset_id=100)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    r = c.post("/fl/tasks/t1/rounds/5/gradients", json={"ciphertext": "x", "nonce": "y"})
    assert r.status_code == 403                                                   # bound to a dataset: its owner's alone, before anything is decrypted
    st["task"]["dataset_id"] = None
    monkeypatch.setattr(fl_routes.fl_db, "has_run", lambda conn, tid: False)
    assert c.post("/fl/tasks/t1/rounds/5/gradients", json={"ciphertext": "x", "nonce": "y"}).status_code != 403    # a legacy task: today's admin access


def test_no_value_of_the_data_is_in_the_progress_reply_or_the_events(progress):
    c, st = progress
    h, rows, _ = standardised(SITES[0])
    text = c.get("/fl/tasks/t1/progress").get_data(as_text=True) + " ".join(e.plain + str(e.technical) for e in st["events"])
    for r in rows[:30]:
        assert r[h.index("person_name")] not in text and r[h.index("postcode")] not in text


# ---- /fl/ui and simulate --------------------------------------------------------------------------------------

class RecCur:
    def __init__(self): self.sql, self.params, self.description = [], [], [("id",)]
    def execute(self, sql, params=()): self.sql.append(" ".join(sql.split())); self.params.append(params)
    def fetchall(self): return []
    def fetchone(self): return (self.run_table,)
    run_table = "_fd.fl_task_runs"
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_the_task_list_page_shows_a_user_only_their_own_tasks_and_an_admin_also_the_legacy_ones_never_tasks_made_from_datasets(ctx, monkeypatch):
    cur = RecCur()
    monkeypatch.setattr(ctx.db, "cursor", lambda: cur, raising=False)
    assert ctx.get("/fl/ui").status_code == 200
    assert "WHERE created_by = %s" in cur.sql[0] and cur.params[0] == (USER,)
    cur.sql.clear(), cur.params.clear()
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    ctx.get("/fl/ui")
    admin = [q for q in cur.sql if "FROM _fd.fl_tasks" in q][0]
    assert "dataset_id IS NULL AND NOT EXISTS (SELECT 1 FROM _fd.fl_task_runs" in admin           # others' tasks: only those bound to no dataset
    cur.run_table = None                                                                           # no run table yet: legacy rule on the dataset id
    cur.sql.clear()
    ctx.get("/fl/ui")
    assert "created_by = %s OR dataset_id IS NULL" in [q for q in cur.sql if "FROM _fd.fl_tasks" in q][0]


def test_simulate_with_datasets_belongs_to_the_task_owner_and_launches_the_run(api, monkeypatch):
    c, st = api
    task = {"id": "t9", "status": "pending", "simulation": True, "created_by": USER, "rounds_total": 10, "dp_epsilon": 10.0, "dp_delta": 1e-5,
            "dp_clip_norm": 0.1, "mu": 0.01, "dp_noise_mult": 1.67, "model_arch": {}}
    monkeypatch.setattr(fl_routes.fl_db, "get_task", lambda conn, tid: dict(task))
    monkeypatch.setattr(tr.dp_budget, "enroll_dataset", lambda *a: None)
    r = post(c, "/fl/tasks/t9/simulate", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 202 and st["specs"][0][1]["task_id"] == "t9" and st["specs"][0][1]["settings"].rounds == 10
    task["created_by"] = "someone-else"
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    assert post(c, "/fl/tasks/t9/simulate", dataset_ids=[1, 2, 3], target_concept=TARGET).status_code == 403


def test_simulate_without_a_dataset_keeps_the_synthetic_behaviour_with_the_noise_added_once(ctx, monkeypatch):
    task = {"id": "t8", "status": "pending", "simulation": True, "created_by": USER, "rounds_total": 2, "dp_epsilon": 5.0, "dp_delta": 1e-5,
            "dp_clip_norm": 1.0, "mu": 0.01, "dp_noise_mult": 1.5, "sim_n_clients": 3, "sim_alpha": 0.5, "dataset_id": None,
            "model_arch": {"input_dim": 4, "hidden_dims": [], "output_dim": 1, "task": "regression"}}
    monkeypatch.setattr(fl_routes.fl_db, "get_task", lambda conn, tid: dict(task))
    for f in ("set_task_status", "create_round", "store_aggregated_weights", "advance_task_round"):
        monkeypatch.setattr(fl_routes.fl_db, f, lambda *a, **k: None)
    seen = []
    import plugins.horizontal_fl.dp_round as dr
    dp_round = dr
    real = dr.dp_aggregate
    monkeypatch.setattr(dr, "dp_aggregate", lambda deltas, c, z, rng=None: seen.append(len(deltas)) or real(deltas, c, z, rng))
    r = ctx.post("/fl/tasks/t8/simulate", json={})
    body = r.get_json()
    assert r.status_code == 200 and body["rounds_completed"] == 2 and seen == [3, 3]                 # one aggregate per round, over 3 sites
    assert "z*C" in body["snr_diagnostic"] and "SNR" not in body["snr_diagnostic"]
    assert body["privacy"] == {"epsilon": body["epsilon_spent"], "delta": 1e-5, "noise_multiplier": 1.5, "clip_norm": 1.0, "sites": 3,
                               "sigma_mean": 0.5, "sensitivity": "2C: replacing one patient", "aggregator_sees_unnoised_updates": True}
    assert "un-noised" in body["snr_diagnostic"] and body["epsilon_spent"] == pytest.approx(dp_round.central_epsilon_after(1.5, 1e-5, 2))


def test_there_is_no_standardise_shortcut_any_more(api):
    c, st = api
    assert post(c, "/fl/train/standardise", dataset_id=3).status_code in (404, 405)


def test_simulate_refuses_a_task_that_is_running_or_done_with_a_400(ctx, monkeypatch):
    for status in ("running", "completed"):
        task = {"id": "t5", "status": status, "simulation": True, "created_by": USER, "rounds_total": 2, "dp_epsilon": 5.0, "dp_delta": 1e-5,
                "dp_clip_norm": 1.0, "mu": 0.01, "dp_noise_mult": 1.5, "sim_n_clients": 3, "sim_alpha": 0.5, "dataset_id": None, "model_arch": {}}
        monkeypatch.setattr(fl_routes.fl_db, "get_task", lambda conn, tid, t=task: dict(t))
        assert ctx.post("/fl/tasks/t5/simulate", json={}).status_code == 400


def test_enrolling_without_the_budget_table_says_so_in_a_plain_sentence(api, monkeypatch):
    c, st = api

    def no_table(conn, ds, total):
        raise RuntimeError('relation "_fd.fl_epsilon_budget" does not exist')
    monkeypatch.setattr(tr.dp_budget, "enroll_dataset", no_table)
    r = post(c, "/fl/train/enrol", dataset_ids=[1], total_budget=20)
    assert r.status_code == 503 and "may not be set up" in r.get_json()["error"] and "relation" not in r.get_data(as_text=True)
    assert c.db.rollbacks >= 1


def test_the_plugin_loads_and_runs_without_torch(api):
    import subprocess
    import sys
    code = ("import sys; sys.modules['torch'] = None; sys.path[:0] = ['.', '..']; "
            "import plugins.horizontal_fl.train_routes, plugins.horizontal_fl.training, plugins.horizontal_fl.dpsgd; print('ok')")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=str(__import__("pathlib").Path(__file__).resolve().parents[2]))
    assert out.stdout.strip().endswith("ok"), out.stderr[-300:]


def test_a_task_that_already_has_a_run_cannot_be_launched_again_and_is_not_changed(api, monkeypatch):
    c, st = api
    task = {"id": "t9", "status": "pending", "simulation": True, "created_by": USER, "rounds_total": 10, "dp_epsilon": 10.0, "dp_delta": 1e-5,
            "dp_clip_norm": 0.1, "mu": 0.01, "dp_noise_mult": 1.67, "model_arch": {}}
    monkeypatch.setattr(fl_routes.fl_db, "get_task", lambda conn, tid: dict(task))
    monkeypatch.setattr(tr.fl_db, "has_run", lambda conn, tid: True)
    r = post(c, "/fl/tasks/t9/simulate", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 400 and r.get_json()["error"] == tr.ALREADY_RUN and not st["specs"] and not st["runs"]


def test_a_task_made_by_the_request_is_deleted_when_anything_fails_before_the_job_starts(api, monkeypatch):
    c, st = api
    monkeypatch.setattr(tr.fl_db, "create_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET)
    assert r.status_code == 500 and r.get_json()["error"] == tr.GENERIC and st["deleted"] == ["t1"] and not st["specs"]
    st["deleted"].clear()
    monkeypatch.setattr(tr.fl_db, "create_run", lambda conn, tid, owner, ids, contract, previous=None: None)
    monkeypatch.setattr(tr.jobs, "start", lambda *a: (_ for _ in ()).throw(RuntimeError("no thread")))
    assert post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET).status_code == 500 and st["deleted"] == ["t1"]


# ---- copies of one hospital, comparisons, and a used-up budget ------------------------------------

def test_two_copies_of_one_hospital_are_warned_about_not_refused(api, monkeypatch):
    c, st = api
    monkeypatch.setattr(tr.kfl, "lineages", lambda cur, owner: [
        {"id": 1, "name": "pfas_st_elara_hospital_0a1b2c3d", "reads": "standardised", "ready": True},
        {"id": 2, "name": "pfas_st_elara_hospital_99ff00aa", "reads": "standardised", "ready": True},
        {"id": 3, "name": "pfas_harbourview_clinic_12345678", "reads": "standardised", "ready": True}])
    body = post(c, "/fl/train/contract", dataset_ids=[1, 2, 3], target_concept=TARGET).get_json()
    assert "same hospital" in body["warning"] and "once" in body["warning"] and "charged twice" in body["warning"]
    assert post(c, "/fl/train/contract", dataset_ids=[1, 3], target_concept=TARGET).get_json()["warning"] is None
    page = c.get("/fl/train").get_data(as_text=True)
    assert 'id="ft-warning"' in page and "j.warning" in page


def test_a_run_is_compared_only_with_a_run_on_another_number_of_sites(api):
    c, st = api
    last = {"task_id": "11111111-1111-1111-1111-111111111111", "dataset_ids": [500, 501, 502]}
    st["last"] = last
    with c.application.test_request_context():
        from flask import g
        g.db = c.db
        assert tr._previous(USER, {}, TARGET, [100, 101, 102]) is None            # fresh copies: still three hospitals
        assert tr._previous(USER, {}, TARGET, [100, 101, 102, 103]) == last["task_id"]
    assert "state.sites !== prev.sites" in c.get("/fl/train").get_data(as_text=True)


@pytest.mark.parametrize("left, asked", [(2.0, True), (None, False), (20.0, False)])
def test_a_used_up_budget_asks_for_advice_and_adds_it(api, monkeypatch, left, asked):
    """The plugin knows no demo: whoever registered a hook on ``kernel.fl`` says how to get going again."""
    c, st = api
    st["problems"] = ["Site 1: the privacy budget has 2 left and the run needs 10."]
    calls = []
    monkeypatch.setattr(tr.kfl, "remaining", lambda cur, ids, owner: left)
    monkeypatch.setattr(tr.kfl, "budget_advice", lambda cur, owner, ids, smallest: calls.append((ids, smallest)) or "Do this.")
    error = post(c, "/fl/train/start", dataset_ids=[1, 2, 3], target_concept=TARGET).get_json()["error"]
    assert error == st["problems"][0] + (" Do this." if asked else "")
    assert calls == ([([100, 101, 102], 2.0)] if asked else [])


def test_the_advice_hook_never_breaks_the_refusal(monkeypatch):
    from kernel import fl as kfl

    def boom(*a):
        raise RuntimeError("x")
    monkeypatch.setattr(kfl, "_advisers", [boom, lambda *a: None])
    assert kfl.budget_advice(None, "u", [1], 2.0) is None
    monkeypatch.setattr(kfl, "_advisers", [boom, lambda *a: "Do this."])
    assert kfl.budget_advice(None, "u", [1], 2.0) == "Do this."
