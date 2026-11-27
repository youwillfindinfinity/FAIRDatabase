"""The GDPR pages with stubs and the real PFAS data (no database): access, risk, protect and the protected result (the noise step is added next)."""
import re

import pytest

from plugins.pipeline_demo.catalogue import check_technical
from plugins.pipeline_demo.story import load_stories, mission_matches
from src.auth import decorators
from src.privacy import gdpr_routes, gdpr_store as store
from gdpr_helpers import HEADER, PATIENTS, ROWS, USER

ALL_GET = ["/gdpr/", "/gdpr/7/risk", "/gdpr/7/protect", "/gdpr/protected/7"]
ALL_POST = ["/gdpr/7/risk", "/gdpr/7/protect"]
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
    for path in ("/gdpr/7/risk", "/gdpr/7/protect", "/gdpr/protected/7"):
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
    assert 'Smallest group (k): <strong data-f="k">1</strong>' in html and "P(29)" in html and 'data-guide="gdpr-to-protect"' in html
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


# ---- step 2: protect -------------------------------------------------------------------------------------------

def measured(ctx):
    ctx.post("/gdpr/7/risk", data=risk_form())


def test_the_protect_page_suggests_a_plan_that_reaches_k_5_and_names_the_trade_off(ctx):
    measured(ctx)
    html = ctx.get("/gdpr/7/protect").get_data(as_text=True)
    for hook in ("gdpr-suggest", "gdpr-plan", "gdpr-before-after", "gdpr-preview", "gdpr-create"):
        assert f'data-guide="{hook}"' in html
    assert 'name="level__birth_date"' in html and "reaches k = 5" in html and "<strong>364</strong> of 400 rows are kept" in html
    assert "What would it cost to keep every column?" in html and "removes 67 of 400 rows" in html
    assert "not against someone who already knows a measurement" in html


def test_previewing_changes_nothing_and_shows_the_effect_of_the_choices(ctx, events):
    measured(ctx)
    events.clear()
    data = risk_form(action="preview", max_suppress="10", **{"level__birth_date": "2", "level__postcode": "0", "level__delivery_date": "2"})
    r = ctx.post("/gdpr/7/protect", data=data)
    assert r.status_code == 200 and "does not reach k = 5" in r.get_data(as_text=True)
    assert not ctx.state["created"] and not events and ctx.db.commits == 1                   # only the measurement was committed


def test_creating_writes_a_protected_dataset_keeping_the_keys_and_dropping_names_then_emits_after_the_commit(ctx, events):
    measured(ctx)
    events.clear()
    r = ctx.post("/gdpr/7/protect", data=risk_form(action="suggest"))                 # what the page proposes
    assert r.status_code == 200
    from src.privacy import generalise
    cols = {c: [row[HEADER.index(c)] for row in ROWS] for c in QI}
    kinds = {c: generalise.guess_kind(c, v) for c, v in cols.items()}
    sug = generalise.suggest(cols, kinds, 5, 0.10)
    form = risk_form(action="create", max_suppress="10", **{f"level__{c}": str(sug.levels[c]) for c in QI})
    r = ctx.post("/gdpr/7/protect", data=form)
    assert r.status_code == 302 and r.headers["Location"].endswith("/gdpr/protected/99")
    made = ctx.state["created"][0]
    assert made["owner_id"] == USER and made["source"]["id"] == 7 and made["k_target"] == 5 and made["k_achieved"] >= 5
    assert "person_name" not in made["header"] and made["header"][0] != "pat_no"      # patient key is passed separately
    assert made["patients"] == PATIENTS and sum(made["keep"]) == len(made["rows"]) == 364
    assert all(len(row) == len(made["header"]) for row in made["rows"])
    assert set(made["dropped"]) >= {"person_name", "birth_date"}
    ev = next(e for e in events if e.event == "gdpr.k_anonymity_reached")
    assert ev.technical["dataset_id"] == 99 and ev.technical["k"] >= 5 and check_technical(ev.event, ev.technical) == []
    assert mission_matches(STORY.mission("protect"), ev.event, ev.technical)
    resource, actor, action, after = ctx.state["audit"][-1]
    assert (resource, actor, action) == ("gdpr_protect", USER, "create") and after["protected_dataset_id"] == 99
    assert all(isinstance(v, (int, list)) for v in after.values()) and ctx.db.commits == 2


def test_the_generalised_values_in_the_new_table_are_the_ones_the_plan_says(ctx):
    measured(ctx)
    ctx.post("/gdpr/7/protect", data=risk_form(action="create", **{"level__birth_date": "3", "level__postcode": "5", "level__delivery_date": "2"}))
    made = ctx.state["created"][0]
    birth = [r[made["header"].index("birth_date")] for r in made["rows"]]
    assert all(len(v) == 9 and v[4] == "-" for v in birth if v)            # "1980-1984"
    year = [r[made["header"].index("delivery_date")] for r in made["rows"]]
    assert all(len(v) == 4 for v in year if v) and "postcode" not in made["header"]


def test_a_plan_that_does_not_reach_k_is_refused_and_nothing_is_created(ctx, events):
    measured(ctx)
    events.clear()
    r = ctx.post("/gdpr/7/protect", data=risk_form(action="create", **{"level__birth_date": "0", "level__postcode": "0", "level__delivery_date": "0"}))
    assert r.status_code == 400 and "leave no rows in groups of at least 5" in r.get_data(as_text=True)
    assert not ctx.state["created"] and not events


def test_a_protected_copy_cannot_be_protected_again(ctx):
    ctx.state["version"] = (3, "protected")
    r = ctx.get("/gdpr/7/protect")
    assert r.status_code == 302 and r.headers["Location"].endswith("/gdpr/protected/7")


def test_bad_levels_are_clamped_to_their_ladder_and_a_missing_or_unreadable_level_means_removed():
    from werkzeug.datastructures import MultiDict
    kinds = {"a": "date", "b": "postcode", "c": "number", "d": "category", "e": "date"}
    got = gdpr_routes._levels_from_form(MultiDict({"level__a": "-4", "level__b": "99", "level__c": "abc", "level__e": " 2 "}),
                                        list(kinds), kinds)
    assert got == {"a": 0, "b": 5, "c": 3, "d": 1, "e": 2}


def test_levels_far_beyond_the_ladder_mean_removal_and_levels_below_zero_mean_the_exact_value(ctx, events):
    measured(ctx)
    r = ctx.post("/gdpr/7/protect", data=risk_form(action="create", **{
        "level__birth_date": "-4", "level__postcode": "-1", "level__delivery_date": "-9"}))
    assert r.status_code == 400 and not ctx.state["created"]            # all exact: nobody is in a group of 5
    ctx.post("/gdpr/7/protect", data=risk_form(action="create", **{
        "level__birth_date": "99", "level__postcode": "99", "level__delivery_date": "99"}))
    made = ctx.state["created"][0]
    assert not {"birth_date", "postcode", "delivery_date"} & set(made["header"])          # all three clamped to "removed"
    assert [p["text"] for p in made["plan"]] == ["column removed"] * 3 and len(made["rows"]) == len(ROWS)


def test_the_result_page_shows_the_plan_and_what_was_dropped(ctx):
    ctx.state["protection"] = {"source": 7, "plan": [{"column": "birth_date", "kind": "date", "level": 3, "text": "5-year band"}],
                               "dropped": ["person_name", "postcode"], "k_target": 5, "k_achieved": 7, "rows_in": 400,
                               "rows_suppressed": 4, "classes": 40, "p29_before": 0.0, "p29_after": 0.61, "at": None}
    html = ctx.get("/gdpr/protected/99").get_data(as_text=True)
    assert "5-year band" in html and "removed (identifies people on its own)" in html and "<strong>7</strong>" in html
    assert 'data-guide="gdpr-result"' in html
    ctx.state["protection"] = None
    assert ctx.get("/gdpr/protected/99").status_code == 404


# ---- the live picture (diagram 2) and the counts-only preview ----------------------------------------------------------

PLAN_FORM = {"qi": QI, "sensitive": ["infant_shannon_12m"], "k": "5", "max_suppress": "10"}


def test_the_preview_returns_counts_only_and_changes_nothing(ctx, events):
    measured(ctx)
    events.clear()
    commits = ctx.db.commits
    r = ctx.post("/gdpr/7/preview", data={**PLAN_FORM, "level__birth_date": "3", "level__postcode": "5", "level__delivery_date": "2"})
    assert r.status_code == 200 and r.mimetype == "application/json"
    body = r.get_json()
    assert set(body) == {"people", "text", "reaches"} and body["reaches"] is True
    assert set(body["people"]) == {"rows", "total", "classes", "k", "unique", "at_risk", "k_target", "suppressed", "per", "red",
                                   "blue", "gone"}
    assert all(isinstance(v, int) for v in body["people"].values()) and body["people"]["at_risk"] == 0
    assert body["people"]["rows"] + body["people"]["suppressed"] == 400 and "reaches k = 5" in body["text"]
    assert ctx.db.commits == commits and not events and not ctx.state["created"] and len(ctx.state["audit"]) == 1
    text = r.get_data(as_text=True)
    assert ROWS[0][0] not in text and "birth_date" not in text and "postcode" not in text      # no value, no column name


def test_the_preview_says_when_the_choices_do_not_reach_k_and_refuses_bad_choices_with_a_fixed_sentence(ctx):
    r = ctx.post("/gdpr/7/preview", data={**PLAN_FORM, "level__birth_date": "0", "level__postcode": "0", "level__delivery_date": "0"})
    assert r.status_code == 200 and r.get_json()["reaches"] is False and "does not reach k = 5" in r.get_json()["text"]
    assert r.get_json()["people"]["gone"] > 0 or r.get_json()["people"]["blue"] == 0
    bad = ctx.post("/gdpr/7/preview", data={**PLAN_FORM, "qi": []})
    assert bad.status_code == 400 and "at least one quasi-identifier" in bad.get_json()["error"]
    name = ctx.post("/gdpr/7/preview", data={**PLAN_FORM, "qi": ["person_name"]})
    assert name.status_code == 400 and "identifies people on its own" in name.get_json()["error"]


def test_the_preview_is_owner_only_needs_the_csrf_token_and_is_post_only(ctx):
    assert ctx.post("/gdpr/8/preview", data=PLAN_FORM).status_code == 404
    assert ctx.get("/gdpr/7/preview").status_code == 405
    ctx.application.config["CSRF_ENABLED"] = True
    with ctx.session_transaction() as s:
        s["_csrf_token"] = "tok"
    assert ctx.post("/gdpr/7/preview", data=PLAN_FORM).status_code == 400
    assert ctx.post("/gdpr/7/preview", data=PLAN_FORM, headers={"X-CSRFToken": "wrong"}).status_code == 400
    assert ctx.post("/gdpr/7/preview", data=PLAN_FORM, headers={"X-CSRFToken": "tok"}).status_code == 200


def test_a_failure_in_the_preview_is_a_fixed_json_error_not_a_redirect_and_not_the_cause(ctx, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret detail 123")
    monkeypatch.setattr(gdpr_routes, "_after_risk", boom)
    r = ctx.post("/gdpr/7/preview", data=PLAN_FORM)
    assert r.status_code == 500 and r.get_json() == {"error": gdpr_routes.TRY_AGAIN} and "secret" not in r.get_data(as_text=True)


def test_the_protect_page_wires_the_picture_to_the_counts_only_endpoint_and_stops_a_double_submit(ctx):
    measured(ctx)
    html = ctx.get("/gdpr/7/protect").get_data(as_text=True)
    assert 'data-preview-url="/gdpr/7/preview"' in html and 'id="gd-after"' in html and 'id="gd-after-text"' in html
    assert "fetch(form.getAttribute" in html and "b.disabled = true" in html and 'value="create"' in html
    assert "setTimeout(run, 300)" in html and "new AbortController()" in html and "pending.abort()" in html      # debounced, latest wins
    assert 'addEventListener("pageshow"' in html and "e.persisted" in html and "create.disabled = false" in html  # Back re-enables Create
    assert html.count('class="gd-people"') == 2 and html.count("<circle") == 4 and "M3 3L11 11" in html      # the legends carry the three shapes
    assert "#D55E00" in html and "#0072B2" in html and "#b42318" not in html and "#067647" not in html


def test_a_second_create_with_the_same_plan_returns_the_first_copy_instead_of_making_another(ctx, events):
    measured(ctx)
    form = risk_form(action="create", max_suppress="10", **{"level__birth_date": "3", "level__postcode": "5", "level__delivery_date": "2"})
    first = ctx.post("/gdpr/7/protect", data=form)
    assert first.status_code == 302 and len(ctx.state["created"]) == 1
    events.clear()
    second = ctx.post("/gdpr/7/protect", data=form)
    assert second.status_code == 302 and second.headers["Location"].endswith("/gdpr/protected/99")
    assert len(ctx.state["created"]) == 1 and not events                                  # nothing made, nothing announced twice
    other = ctx.post("/gdpr/7/protect", data={**form, "level__delivery_date": "3"})       # another plan is another copy
    assert other.status_code == 302 and len(ctx.state["created"]) == 2
    scored = ctx.post("/gdpr/7/protect", data={**form, "sensitive": ["pfoa"]})            # same plan, another sensitive column
    assert scored.status_code == 302 and len(ctx.state["created"]) == 3 and ctx.state["created"][2]["sensitive"] == ["pfoa"]
    assert ctx.post("/gdpr/7/protect", data={**form, "sensitive": ["pfoa"]}).status_code == 302 and len(ctx.state["created"]) == 3


def test_an_empty_dataset_is_said_to_have_no_rows_not_to_be_too_large(ctx, monkeypatch):
    monkeypatch.setattr(store, "read", lambda cur, source, user: ("pat_no", HEADER, [], []))
    text = ctx.get("/gdpr/7/protect", follow_redirects=True).get_data(as_text=True)
    assert "has no rows" in text and "too large" not in text


def test_a_dataset_over_the_row_limit_still_says_it_is_too_large(ctx, monkeypatch):
    big = [list(ROWS[0])] * (20_000 + 1)
    monkeypatch.setattr(store, "read", lambda cur, source, user: ("pat_no", HEADER, ["k"] * len(big), big))
    assert "too large" in ctx.get("/gdpr/7/protect", follow_redirects=True).get_data(as_text=True)


def test_p29_of_the_measured_choices_is_reused_at_create_and_not_computed_again(ctx, monkeypatch):
    calls = []
    real = gdpr_routes.risk_module.p29
    monkeypatch.setattr(gdpr_routes.risk_module, "p29", lambda *a: calls.append(a[2]) or real(*a))
    measured(ctx)
    assert len(calls) == 1                                                                 # the measurement
    form = risk_form(action="create", max_suppress="10", **{"level__birth_date": "3", "level__postcode": "5", "level__delivery_date": "2"})
    ctx.post("/gdpr/7/protect", data=form)
    assert len(calls) == 2                                                                 # only the protected table is scored
    assert ctx.state["created"][0]["p29_before"] == ctx.state["assessment"]["p29"]
    calls.clear()
    ctx.state["assessment"] = {**ctx.state["assessment"], "qi": ["birth_date"]}            # measured with other choices: computed
    ctx.state["created"].clear()
    ctx.post("/gdpr/7/protect", data={**form, "level__delivery_date": "4"})
    assert len(calls) == 2


def test_the_protected_page_says_the_copy_is_still_pseudonymised_personal_data_and_draws_the_removed_rows(ctx):
    ctx.state["protection"] = {"source": 7, "plan": [{"column": "birth_date", "kind": "date", "level": 3, "text": "5-year band"}],
                               "dropped": ["person_name"], "k_target": 5, "k_achieved": 7, "rows_in": 400,
                               "rows_suppressed": 36, "classes": 40, "p29_before": 0.0, "p29_after": 0.61, "at": None}
    html = ctx.get("/gdpr/protected/99").get_data(as_text=True)
    assert "still pseudonymised personal data under the GDPR, not anonymous" in html and "patient key is kept" in html
    assert re.search(r'data-gone="36"', html) and "cross: removed" in html
