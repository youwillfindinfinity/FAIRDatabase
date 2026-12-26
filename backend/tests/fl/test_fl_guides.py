"""Act 5 Show me: a walk through the board and the training page on the generated PFAS data, finding a usable element for every
guide step of the two Act 5 missions, and checking that each mission completes on what the routes emit (stub database). The walk
is done twice: from the run-through, and from the federated-learning track, whose sites arrive prepared."""
from html.parser import HTMLParser

import pytest

from fl_helpers import SITES, TARGET, USER, contract_for
from kernel import trace
from plugins.horizontal_fl import db as fl_db, train_routes as tr
from plugins.pipeline_demo import loading, routes as demo_routes
from plugins.pipeline_demo.catalogue import check_technical
from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.story import load_stories, mission_matches

STORY = load_stories()["pfas"]
TRACK = load_stories()["pfas-fl"]
EARLIER = {"load-data", "find-identifiers", "map-terms", "harmonise-units", "describe", "find-risk", "protect"}


class Hooks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "data-guide" in a:
            self.found.setdefault(a["data-guide"], []).append((tag, a))


def hooks(html):
    p = Hooks()
    p.feed(html)
    return p.found


def clickable(tag, attrs):
    return tag in ("a", "button", "summary") or (tag == "input" and attrs.get("type") in ("submit", "button", "checkbox", "radio"))


@pytest.fixture(params=[(STORY, EARLIER), (TRACK, set())], ids=["run-through", "track"])
def walk(request, ctx, monkeypatch, tmp_path):
    story, done = request.param
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": story.slug}, story, done))
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    rows = [{"site": n, "role": "main", "table_name": f"u{i}", "dataset_id": 6 + i, "first_table": f"u{i}_p1"} for i, n in enumerate(SITES[:3])]
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: rows)
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {6: 16, 7: 17, 8: 18})
    monkeypatch.setattr(loading, "unit_conversion_dataset", lambda *a: None)
    monkeypatch.setattr(loading, "fair_scores", lambda db, owner, ids: {})
    monkeypatch.setattr(loading, "protected_copies", lambda db, owner, ids: {})
    monkeypatch.setattr(tr.kfl, "lineages", lambda cur, owner: [
        {"id": 6 + i, "name": f"u{i}", "reads": "standardised", "ready": True} for i in range(3)]
        + [{"id": 9, "name": "u3", "reads": "original", "ready": False}])
    monkeypatch.setattr(tr.fl_db, "runs_ready", lambda cur: True)
    monkeypatch.setattr(tr.fl_db, "latest_run", lambda conn, owner: None)
    monkeypatch.setattr(tr.fl_db, "runs_to_announce", lambda conn, owner, limit=3: [])
    with ctx.session_transaction() as s:
        s["demo_session_id"] = 9
    return ctx


def pages(c):
    out = {}
    for path in ("/demo/board", "/fl/train"):
        r = c.get(path)
        assert r.status_code == 200, (path, r.status_code)
        out[path] = hooks(r.get_data(as_text=True))
    return out


def test_every_step_of_the_two_act_5_missions_finds_a_usable_target_on_its_pages(walk):
    found = pages(walk)
    for slug in ("train", "add-site"):
        mission = STORY.mission(slug)
        assert 1 < len(mission.guide) <= 8, slug
        for step in mission.guide:
            name = step.target.split(":", 1)[1]
            on = found.get(step.page.split("?")[0], {}).get(name, [])
            if not on and step.page == "/demo/board":
                on = found["/demo/board"].get(name, [])
            assert on, (slug, step.target)
            if step.action == "click":
                assert any(clickable(tag, attrs) for tag, attrs in on), (slug, step.target, on)


def test_the_board_links_to_the_training_page_and_the_page_links_back_to_standardise_for_a_site_that_needs_it(walk):
    found = pages(walk)
    assert found["/demo/board"]["fl"][0][0] == "a" and found["/demo/board"]["fl"][0][1]["href"] == "/fl/train"
    assert found["/fl/train"]["fl-standardise-link"][0][1]["href"] == "/standardise/9/map"       # the fourth hospital is not standardised


def test_a_training_run_completes_the_train_mission_and_a_fourth_site_completes_add_site(walk, monkeypatch):
    got = []
    trace.add_listener(got.append)
    try:
        contract3 = contract_for(SITES[:3])
        contract4 = contract_for(SITES)
        task = {"id": "t1", "status": "completed", "rounds_total": 10, "created_by": USER, "dp_epsilon": 10.0, "dp_delta": 1e-5,
                "dp_clip_norm": 0.5, "dp_noise_mult": 1.67}
        rounds = [{"round": i, "epsilon_round": 1.0, "epsilon_total": float(i), "clip_norm": 0.5, "noise_multiplier": 1.67, "sigma": 0.835,
                   "sampling_rate": 0.1, "batch": 32, "local_steps": 10, "rmse": 0.34, "r2": 0.1, "sites": 3} for i in range(1, 11)]
        run = {"task_id": "t1", "owner_id": USER, "dataset_ids": [16, 17, 18], "contract": contract3, "rounds": rounds, "results": {},
               "stop_reason": None, "previous_task_id": None}
        runs = {"t1": run}
        monkeypatch.setattr(tr.fl_db, "claim_announcements", lambda conn, tid, seen, fin: (1, seen, fin))
        monkeypatch.setattr(tr.fl_db, "get_run", lambda conn, tid, owner=None: runs.get(tid))
        tr._announce(walk.db, task, run)
        runs["t2"] = dict(run, task_id="t2", contract=contract4, previous_task_id="t1")
        tr._announce(walk.db, dict(task, id="t2"), runs["t2"])
    finally:
        trace.remove_listener(got.append)
    by = {}
    for e in got:
        by.setdefault(e.event, []).append(e)
    for e in got:
        assert check_technical(e.event, e.technical) == [], e.event
    finished = by["fl.training_finished"]
    assert mission_matches(STORY.mission("train"), "fl.training_finished", finished[0].technical) and finished[0].technical["sites"] == 3
    assert finished[1].technical["sites"] == 4
    added = by["fl.site_added"]
    assert len(added) == 1 and mission_matches(STORY.mission("add-site"), "fl.site_added", added[0].technical)
    assert len(by["fl.round_finished"]) == 20
    bare = {k: v for k, v in by["fl.round_finished"][0].technical.items() if k not in ("rmse", "r2")}
    assert check_technical("fl.round_finished", bare) == []                    # a classification run has neither: left out, never zero
    assert check_technical("fl.round_finished", dict(bare, rmse=0.3)) == []


def test_the_events_hold_counts_and_epsilons_only_and_never_a_site_name(walk):
    from plugins.pipeline_demo.catalogue import EVENTS
    for name in ("fl.contract_checked", "fl.round_finished", "fl.training_finished", "fl.site_added"):
        assert EVENTS[name]["data_fields"] == (["contract"] if name == "fl.contract_checked" else [])
        assert all(t in (int, float, str) for t in EVENTS[name]["fields"].values())
        assert not {"site", "label", "name", "dataset"} & set(EVENTS[name]["fields"])


def test_a_user_who_follows_the_guide_finds_the_run_announced_and_compared_with_no_hand_made_request(walk, monkeypatch):
    """B1 as a user lives it: start a run, close the tab, come back to the board and the page. Nothing here builds a previous_task_id:
    the second run is compared with the first because it is the owner's latest completed run on other sites."""
    st = {"claimed": 0, "finish": False}
    contract3, contract4 = contract_for(SITES[:3]), contract_for(SITES)
    entry = lambda i: {"round": i, "epsilon_round": 1.0, "epsilon_total": float(i), "clip_norm": 0.5, "noise_multiplier": 1.67, "sigma": 0.835,
                       "sampling_rate": 0.1, "batch": 32, "local_steps": 10, "rmse": 0.34, "r2": 0.1, "sites": 3}
    task = {"id": "t1", "status": "completed", "rounds_total": 10, "created_by": USER, "dp_epsilon": 10.0, "dp_delta": 1e-5}
    run = {"task_id": "t1", "owner_id": USER, "dataset_ids": [16, 17, 18], "contract": contract3, "rounds": [entry(i) for i in range(1, 11)],
           "results": {}, "stop_reason": None, "previous_task_id": None}

    def claim(conn, tid, seen, finished):
        first, st["claimed"] = st["claimed"] + 1, max(st["claimed"], seen)
        fin = finished and not st["finish"]
        st["finish"] = st["finish"] or finished
        return first, seen, fin
    monkeypatch.setattr(tr.fl_db, "claim_announcements", claim)
    monkeypatch.setattr(tr.fl_db, "runs_to_announce", lambda conn, owner, limit=3: [(task, run)])
    monkeypatch.setattr(tr.fl_db, "latest_run", lambda conn, owner: run)
    got = []
    trace.add_listener(got.append)
    try:
        board = walk.get("/demo/board")                                     # the run finished while nothing polled
        assert board.status_code == 200
        n_after_board = len([e for e in got if e.event == "fl.round_finished"])
        assert n_after_board == 10 and len([e for e in got if e.event == "fl.training_finished"]) == 1
        page = walk.get("/fl/train").get_data(as_text=True)                  # the page, then the board again: nothing is announced twice
        walk.get("/demo/board")
    finally:
        trace.remove_listener(got.append)
    assert 'data-resume="t1"' in page
    assert len([e for e in got if e.event == "fl.round_finished"]) == 10 and len([e for e in got if e.event == "fl.training_finished"]) == 1
    # the second run, with a fourth hospital: compared with the first with no id given
    monkeypatch.setattr(tr.fl_db, "latest_completed_run", lambda conn, owner, target: {"task_id": "11111111-1111-1111-1111-111111111111", "dataset_ids": [16, 17, 18]})
    with walk.application.test_request_context():
        from flask import g
        g.db = walk.db
        assert tr._previous(USER, {}, TARGET, [16, 17, 18, 19]) == "11111111-1111-1111-1111-111111111111"


def test_the_contract_is_checked_again_before_every_run_the_guide_asks_for():
    """Train stays switched off after a finished run until the contract is checked again."""
    for slug in ("train", "add-site"):
        hooks_in_order = [s.target for s in TRACK.mission(slug).guide]
        assert hooks_in_order.index("guide:fl-check-contract") < hooks_in_order.index("guide:fl-start")


def test_show_me_points_the_standardise_step_at_the_site_that_has_no_standardised_copy(walk, monkeypatch):
    rows = loading.session_datasets(None, 9) + [
        {"site": SITES[3], "role": "held_back", "table_name": "u3", "dataset_id": 9, "first_table": "u3_p1"}]
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: rows)
    found = hooks(walk.get("/demo/board").get_data(as_text=True))
    assert [a["href"] for _, a in found["standardise"]] == ["/standardise/9/map"]


def test_the_sites_the_track_prepares_fit_one_training_contract(monkeypatch):
    """The prepared start standardises with the default choices: all three sites must then be able to train."""
    from tests.standardise.auto_helpers import SITE_NAMES, FakeStore
    from kernel import standardise as ks
    from src.fl import contract as fc
    from src.standardise import auto
    sites = []
    for i, name in enumerate(SITE_NAMES):
        store = FakeStore(name)
        monkeypatch.setattr(auto, "store", store)
        ks.standardise_defaults(None, USER, i)
        rows = [["" if v is None else v for v in r] for r in store.outcome.rows]
        sites.append({"dataset_id": 100 + i, "std_id": 10 + i, "kind": "standardised", "label": name,
                      "header": store.outcome.header, "rows": rows, "dictionary": store.outcome.dictionary})
    contract, _ = fc.build_from_sites(sites, TARGET)
    assert len(contract["sites"]) == 3 and {s["status"] for s in contract["sites"]} <= {"ok", "imputed"}


def test_the_contract_check_route_emits_an_event_the_catalogue_accepts(walk, monkeypatch):
    from fl_helpers import prepared
    monkeypatch.setattr(tr, "_prepared", lambda cur, payload: prepared(SITES[:3]))
    got = []
    trace.add_listener(got.append)
    try:
        assert walk.post("/fl/train/contract", json={"dataset_ids": [6, 7, 8], "target_concept": TARGET}).status_code == 200
    finally:
        trace.remove_listener(got.append)
    (ev,) = [e for e in got if e.event == "fl.contract_checked"]
    assert check_technical(ev.event, ev.technical) == []


def test_following_the_add_site_guide_leaves_a_run_the_budget_check_accepts(walk, monkeypatch):
    """The fourth hospital has no budget until the guide's enrol step; afterwards nothing stops the run."""
    from src.fl import budget as fb
    budgets = {std: {"total": 20.0, "spent": 10.0} for std in (16, 17, 18)}          # one default run already spent
    monkeypatch.setattr(fb.gdpr_store, "lineage_budgets", lambda cur, ds, owner: [
        dict(dataset_id=ds, **budgets[ds], remaining=budgets[ds]["total"] - budgets[ds]["spent"])] if ds in budgets else [])
    monkeypatch.setattr(tr.kfl, "locate", lambda cur, ds, owner: {"std_id": ds + 10})
    monkeypatch.setattr(tr.dp_budget, "enroll_dataset", lambda conn, ds, total: budgets.setdefault(ds, {"spent": 0.0}).update(total=total))
    steps = [s.target for s in TRACK.mission("add-site").guide]
    assert steps.index("guide:fl-check-contract") < steps.index("guide:fl-enrol") < steps.index("guide:fl-start")
    assert tr.kfl.problems(None, [16, 17, 18, 19], USER, 10.0)                      # before: the new site is refused
    assert walk.post("/fl/train/enrol", json={"dataset_ids": [6, 7, 8, 9], "total_budget": 20}).status_code == 200
    assert tr.kfl.problems(None, [16, 17, 18, 19], USER, 10.0) == []
