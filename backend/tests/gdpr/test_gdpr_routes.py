"""The GDPR pages with stubs and the real PFAS data (no database): access and the risk step (the next tasks extend it)."""
import re

import pytest

from plugins.pipeline_demo.catalogue import check_technical
from plugins.pipeline_demo.story import load_stories, mission_matches
from src.auth import decorators
from src.privacy import gdpr_routes, gdpr_store as store
from gdpr_helpers import HEADER, PATIENTS, ROWS, USER

ALL_GET = ["/gdpr/", "/gdpr/7/risk"]
ALL_POST = ["/gdpr/7/risk"]
QI = ["birth_date", "postcode", "delivery_date"]
STORY = load_stories()["pfas"]


def flashed(client):
    with client.session_transaction() as s:
        return [m for _, m in s.get("_flashes", [])]


def risk_form(**kw):
    data = {"qi": QI, "sensitive": ["infant_shannon_12m"], "k": "5"}
    data.update(kw)
    return data


# ---- access ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ALL_GET)
def test_anonymous_is_sent_away(ctx, path):
    assert ctx.application.test_client().get(path).status_code == 302


@pytest.mark.parametrize("role", ["visualizer", "accessor"])
@pytest.mark.parametrize("path", ALL_GET)
def test_other_roles_are_refused(ctx, monkeypatch, role, path):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    assert ctx.get(path).status_code == 403


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_admin_curator_and_tester_may_use_it(ctx, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    assert ctx.get("/gdpr/7/risk").status_code == 200 and ctx.get("/gdpr/").status_code == 200


def test_someone_elses_dataset_is_a_404_even_for_an_admin_on_every_route_and_nothing_is_written(ctx, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    monkeypatch.setattr(store, "own_dataset", lambda cur, ds, user: None)
    for path in ("/gdpr/7/risk",):
        assert ctx.get(path).status_code == 404
    for path in ALL_POST:
        assert ctx.post(path, data=risk_form(action="create")).status_code == 404
    st = ctx.state
    assert not st["assessments"] and not st["created"] and not st["noise"] and not st["audit"] and ctx.db.commits == 0


def test_the_existing_ownership_helper_is_consulted_and_a_refusal_is_a_403(ctx, monkeypatch):
    def refuse(*a):
        raise PermissionError("forbidden")
    monkeypatch.setattr(gdpr_routes, "assert_can_modify_dataset", refuse)
    assert ctx.get("/gdpr/7/risk").status_code == 403
    assert all(ctx.post(p, data=risk_form()).status_code == 403 for p in ALL_POST)


@pytest.mark.parametrize("path", ALL_POST)
def test_every_post_needs_the_csrf_token(ctx, path):
    ctx.application.config["CSRF_ENABLED"] = True
    assert ctx.post(path, data=risk_form(action="create", epsilon="1")).status_code == 400
    assert not ctx.state["assessments"] and not ctx.state["created"] and not ctx.state["noise"]


@pytest.mark.parametrize("path", ALL_GET)
def test_missing_tables_give_a_plain_503_message(ctx, monkeypatch, path):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    r = ctx.get(path)
    assert r.status_code == 503 and "GDPR protection is not set up on this database yet" in r.get_data(as_text=True)


@pytest.mark.parametrize("path", ALL_POST)
def test_missing_tables_do_not_break_a_post(ctx, monkeypatch, path):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    assert ctx.post(path, data=risk_form(action="create")).status_code == 503


def test_a_database_error_is_a_fixed_message_a_rollback_and_a_log_line_without_the_message(ctx, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("connection lost, row ('Ada Lovelace', '1815-12-10') typed-secret")
    monkeypatch.setattr(store, "read", boom)
    r = ctx.get("/gdpr/7/risk")
    assert r.status_code == 302 and r.headers["Location"].endswith("/gdpr/") and ctx.db.rollbacks == 1
    assert any("Something went wrong" in m for m in flashed(ctx)) and not any("Ada" in m for m in flashed(ctx))
    assert "RuntimeError" in caplog.text and "Ada" not in caplog.text and "typed-secret" not in caplog.text


def test_a_dataset_that_is_too_big_is_a_fixed_plain_message(ctx, monkeypatch):
    def big(cur, source, user):
        raise store.GdprProblem("This dataset is too large or too wide to assess here (one table, at most 20,000 rows).")
    monkeypatch.setattr(store, "read", big)
    assert ctx.get("/gdpr/7/risk").status_code == 302 and any("too large" in m for m in flashed(ctx))


def test_the_list_links_each_dataset_to_the_risk_page_with_a_guide_hook_in_black_on_white(ctx):
    html = ctx.get("/gdpr/").get_data(as_text=True)
    assert "/gdpr/7/risk" in html and 'data-guide="gdpr-dataset"' in html and "color:#111" in html


# ---- step 1: risk ---------------------------------------------------------------------------------------------

def test_the_risk_page_proposes_the_columns_that_look_like_quasi_identifiers_and_leaves_the_names_out(ctx):
    html = ctx.get("/gdpr/7/risk").get_data(as_text=True)
    for c in QI:
        assert f'name="qi" value="{c}" checked' in html
    assert 'name="qi" value="person_name"' not in html and "person_name" in html           # named as left out
    assert 'data-guide="gdpr-risk-form"' in html and 'data-guide="gdpr-run-risk"' in html and 'name="csrf_token"' in html


def test_measuring_stores_the_numbers_audits_them_commits_then_emits_the_event_with_counts_only(ctx, events):
    r = ctx.post("/gdpr/7/risk", data=risk_form())
    assert r.status_code == 302 and r.headers["Location"].endswith("/gdpr/7/risk")
    ds, result, qi, sens, p29 = ctx.state["assessments"][0]
    assert (ds, qi, sens) == (7, QI, ["infant_shannon_12m"]) and result.rows == 400 and result.k == 1 and result.unique >= 380
    assert p29 == 0.0                                                    # someone is alone in their group
    ev = next(e for e in events if e.event == "gdpr.risk_assessed")
    assert ev.technical == {"dataset_id": 7, "k": 1, "p29": 0.0, "at_risk": result.at_risk} and ev.pillar == "gdpr"
    assert type(ev.technical["p29"]) is float and check_technical(ev.event, ev.technical) == []
    assert mission_matches(STORY.mission("find-risk"), ev.event, ev.technical)
    resource, actor, action, after = ctx.state["audit"][0]
    assert (resource, actor, action) == ("gdpr_risk", USER, "create") and ctx.db.commits == 1
    assert set(after) == {"dataset_id", "rows", "classes", "k", "unique", "at_risk", "k_target", "quasi_columns", "p29_computed"}
    assert all(isinstance(v, (int, bool)) for v in after.values())


def test_the_risk_page_shows_the_diagram_the_numbers_and_p29_after_a_measurement(ctx):
    ctx.post("/gdpr/7/risk", data=risk_form())
    html = ctx.get("/gdpr/7/risk").get_data(as_text=True)
    svg = re.search(r'<svg class="gd-people"[^>]*data-per="(\d+)" data-red="(\d+)" data-blue="(\d+)" data-gone="(\d+)"', html)
    assert svg and int(svg.group(2)) > 300 and int(svg.group(4)) == 0 and 'data-guide="gdpr-risk-diagram"' in html
    assert "<circle" in html and "#D55E00" in html and "#0072B2" in html and "filled" in html and "ring" in html     # shape and colour
    assert 'Smallest group (k): <strong data-f="k">1</strong>' in html and "P(29)" in html
    assert "Ada" not in html and ROWS[0][0] not in html                  # no value of any row on the page


@pytest.mark.parametrize("bad, fragment", [
    ({"qi": []}, "at least one quasi-identifier"),
    ({"qi": ["person_name"]}, "identify people on their own"),
    ({"qi": ["no_such_column"]}, "at least one quasi-identifier"),
    ({"qi": QI + ["bmi", "pfoa", "pfos"]}, "at most 4"),
])
def test_a_bad_selection_measures_nothing_and_says_why_in_a_fixed_sentence(ctx, events, bad, fragment):
    r = ctx.post("/gdpr/7/risk", data=risk_form(**bad))
    assert r.status_code == 400 and fragment in r.get_data(as_text=True)
    assert not ctx.state["assessments"] and not events and ctx.db.commits == 0


def test_the_patient_key_cannot_be_a_quasi_identifier_and_k_falls_back_to_the_default(ctx):
    ctx.post("/gdpr/7/risk", data=risk_form(qi=["pat_no", "birth_date"], k="999"))
    ds, result, qi, sens, p29 = ctx.state["assessments"][0]
    assert qi == ["birth_date"] and result.k_target == 5


def test_p29_is_zero_in_the_event_when_it_cannot_be_computed_and_the_page_says_so(ctx, events):
    ctx.post("/gdpr/7/risk", data=risk_form(sensitive=[]))
    assert ctx.state["assessments"][0][4] is None
    assert next(e for e in events if e.event == "gdpr.risk_assessed").technical["p29"] == 0.0
    assert "not computed" in ctx.get("/gdpr/7/risk").get_data(as_text=True)
