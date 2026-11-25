"""Standardise pages, part 2: units, value check, the new dataset, the result and the Show me hook (no database)."""
import pytest

from src.auth import decorators
from src.standardise import guide, pipeline, routes as std_routes, store
from src.standardise.pipeline import Mapping
from std_helpers import HEADER, PATIENTS, ROWS, SITE, SOURCE, SUGGESTED, USER, flashed


def test_a_version_cannot_be_standardised_again(ctx, monkeypatch):
    monkeypatch.setattr(store, "version_row", lambda cur, ds: (3, "standardised"))
    r = ctx.get("/standardise/7/map")
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/result/7")


@pytest.mark.parametrize("path", ["/standardise/7/units", "/standardise/7/issues"])
def test_every_post_needs_the_csrf_token(ctx, path):
    ctx.application.config["CSRF_ENABLED"] = True
    assert ctx.post(path, data={}).status_code == 400


@pytest.mark.parametrize("path", ["/standardise/7/units", "/standardise/7/issues", "/standardise/result/7"])
def test_missing_tables_give_a_plain_message_on_every_step(ctx, monkeypatch, path):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    r = ctx.get(path)
    assert r.status_code == 503 and "not set up on this database yet" in r.get_data(as_text=True)


@pytest.mark.parametrize("role", ["visualizer", "accessor"])
@pytest.mark.parametrize("path", ["/standardise/7/units", "/standardise/7/issues", "/standardise/result/7"])
def test_other_roles_are_refused_on_every_step(ctx, monkeypatch, role, path):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    assert ctx.get(path).status_code == 403


@pytest.mark.parametrize("path", ["/standardise/7/units", "/standardise/7/issues", "/standardise/result/7"])
def test_anonymous_is_sent_away_from_every_step(ctx, path):
    assert ctx.application.test_client().get(path).status_code == 302


# ---- step 2: units --------------------------------------------------------------------------------------

def test_the_units_page_shows_unit_target_and_before_after(ctx):
    html = ctx.get("/standardise/7/units").get_data(as_text=True)
    assert "nmol/L" in html and "ng/mL" in html and 'data-guide="units-table"' in html
    assert 'data-guide="save-units"' in html and 'data-guide="next-issues"' in html


def test_the_units_page_needs_a_saved_mapping_first(ctx):
    ctx.state["mappings"] = []
    r = ctx.get("/standardise/7/units")
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/7/map")


def test_saving_units_emits_the_event_with_the_number_of_converted_values(ctx, events):
    form = {f"unit__{m.column}": "nmol/L" for m in SUGGESTED if m.concept in ("pfoa", "pfos")}
    r = ctx.post("/standardise/7/units", data=form)
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/7/issues")
    ev = next(e for e in events if e.event == "standardise.units_harmonised")
    assert ev.technical == {"dataset_id": 7, "converted_values": 800, "concepts": 2}
    assert set(ctx.state["units"].values()) == {"nmol/L"}


def test_a_unit_that_is_not_in_the_table_is_refused(ctx, events):
    form = {f"unit__{m.column}": "furlongs" for m in SUGGESTED if m.concept in ("pfoa", "pfos")}
    r = ctx.post("/standardise/7/units", data=form)
    assert r.status_code == 400 and not events and not ctx.state["units"]


# ---- step 3: value issues and the new dataset -----------------------------------------------------------

def test_the_issues_page_lists_the_negative_values_with_a_choice_for_each(ctx):
    html = ctx.get("/standardise/7/issues").get_data(as_text=True)
    assert html.count("Negative concentration") == 2
    assert 'name="d:PFOAnmolL:negative"' in html and 'value="missing"' in html and 'value="drop"' in html
    assert 'value="keep"' in html and 'data-guide="issues-table"' in html and 'data-guide="save-issues"' in html


def test_the_issues_page_sends_you_back_when_a_unit_is_missing(ctx):
    ctx.state["mappings"] = [Mapping(m.column, m.concept) if m.concept in ("pfoa", "pfos") else m for m in SUGGESTED]
    r = ctx.get("/standardise/7/issues")
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/7/units")


def test_every_problem_needs_a_decision_before_anything_is_created(ctx, events):
    r = ctx.post("/standardise/7/issues", data={"d:PFOAnmolL:negative": "missing"})
    assert r.status_code == 400 and not ctx.state["created"] and not events


def test_deciding_creates_the_new_dataset_and_emits_the_events_after_the_commit(ctx, events):
    form = {"d:PFOAnmolL:negative": "missing", "d:PFOSnmolL:negative": "drop"}
    r = ctx.post("/standardise/7/issues", data=form)
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/result/99")
    kw = ctx.state["created"][0]
    assert kw["owner_id"] == USER and kw["source"] == SOURCE and kw["patient_col"] == "pat_no"
    assert kw["patients"] == PATIENTS and len(kw["outcome"].rows) == 400 - 4
    assert ctx.db.commits == 1
    names = [e.event for e in events]
    assert names == ["standardise.value_issues_resolved", "standardise.dataset_created"]
    resolved = events[0].technical
    assert resolved == {"dataset_id": 7, "issues": 2, "resolved": 10}
    assert events[1].technical["source_dataset_id"] == 7 and events[1].technical["dataset_id"] == 99


def test_a_failed_creation_emits_nothing(ctx, events, monkeypatch):
    def boom(cur, **kw):
        raise RuntimeError("disk full")
    monkeypatch.setattr(store, "create_version", boom)
    r = ctx.post("/standardise/7/issues", data={"d:PFOAnmolL:negative": "keep", "d:PFOSnmolL:negative": "keep"})
    assert r.status_code == 302 and not events and ctx.db.rollbacks >= 1


def test_a_refused_creation_flashes_a_fixed_message_never_the_exception_text(ctx, events, monkeypatch):
    def refuse(cur, **kw):
        raise ValueError("secret detail /srv/data/path")
    monkeypatch.setattr(store, "create_version", refuse)
    r = ctx.post("/standardise/7/issues", data={"d:PFOAnmolL:negative": "keep", "d:PFOSnmolL:negative": "keep"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/7/issues") and not events
    messages = flashed(ctx)
    assert any("could not be created" in m for m in messages)
    assert not any("secret" in m or "/srv" in m for m in messages)


def test_dropping_every_row_is_refused_before_anything_is_created(ctx, events, monkeypatch):
    monkeypatch.setattr(store, "read_dataset", lambda cur, source, user: ("pat_no", ["PFOAnmolL"], ["h1", "h2"],
                                                                         [["-1"], ["-2"]]))
    ctx.state["mappings"] = [Mapping("PFOAnmolL", "pfoa", "nmol/L")]
    r = ctx.post("/standardise/7/issues", data={"d:PFOAnmolL:negative": "drop"})
    assert r.status_code == 400 and not ctx.state["created"] and not events
    assert "Every row would be dropped" in r.get_data(as_text=True)


def test_the_unit_messages_are_fixed_text(ctx):
    r = ctx.post("/standardise/7/units", data={f"unit__{m.column}": "furlongs" for m in SUGGESTED})
    assert r.status_code == 400 and "Choose a unit for every concentration column." in r.get_data(as_text=True)
    assert "furlongs" not in r.get_data(as_text=True)


# ---- step 4: the result ---------------------------------------------------------------------------------

def test_the_result_page_shows_the_report_and_the_dictionary(ctx, monkeypatch):
    from src.standardise import pipeline
    analysis = pipeline.analyse(HEADER, ROWS, SUGGESTED)
    out = pipeline.apply(analysis, SUGGESTED, {g.key: "missing" for g in analysis.groups.values()}, "pat_no")
    monkeypatch.setattr(store, "load_report", lambda cur, ds, user: (3, out.report, out.dictionary))
    html = ctx.get("/standardise/result/7").get_data(as_text=True)
    assert "Report" in html and "Data dictionary" in html and "CHEBI:" in html and "ng/mL" in html
    assert "Negative concentration" in html and "set as missing" in html and "UBERON:" in html
    assert 'data-guide="std-report"' in html and "color:#111" in html


def test_the_result_page_marks_unverified_terms_counts_recodes_and_shows_the_loinc_notice(ctx, monkeypatch):
    from src.standardise import concepts as concept_dictionary
    m = [Mapping("sex", "sex"), Mapping("water", "custom", None, "CHEBI:15377", "water", "user", False)]
    analysis = pipeline.analyse(["sex", "water"], [["M", "1"], ["female", "2"]], m)
    out = pipeline.apply(analysis, m, {}, "pid")
    monkeypatch.setattr(store, "load_report", lambda cur, ds, user: (3, out.report, out.dictionary))
    monkeypatch.setattr(concept_dictionary, "loinc_notice", lambda: "LOINC NOTICE TEST")
    html = ctx.get("/standardise/result/7").get_data(as_text=True)
    assert "(unverified)" in html and "Sex values written as another code: 1" in html and "LOINC NOTICE TEST" in html


def test_a_result_that_does_not_exist_is_a_404(ctx, monkeypatch):
    monkeypatch.setattr(store, "load_report", lambda cur, ds, user: None)
    assert ctx.get("/standardise/result/7").status_code == 404



# ---- the Show me hook: follow it on the generated PFAS data ------------------------------------------------

def test_the_dataset_the_guide_points_at_is_the_one_that_needs_a_conversion_and_following_it_converts(ctx, events,
                                                                                                       monkeypatch):
    from plugins.pipeline_demo.datasets import pfas
    from src.dashboard.helpers import _clean_identifier
    sites = pfas.build().sites                                  # ids 1..4 in board order
    data = {i + 1: ("pat_no", [_clean_identifier(c) for c in site.columns], [r[0] for r in site.rows],
                    [list(r[1:]) for r in site.rows]) for i, site in enumerate(sites)}
    monkeypatch.setattr(store, "own_dataset", lambda cur, ds, user: {**SOURCE, "id": ds} if ds in data else None)
    monkeypatch.setattr(store, "read_dataset", lambda cur, source, user: data[source["id"]])
    monkeypatch.setattr(store, "load_mappings", lambda cur, ds: [])
    picked = guide.rescaling_datasets(None, USER, [1, 2, 3, 4])
    assert [sites[i - 1].name for i in picked] == ["Harbourview Clinic"]       # St. Elara, Ridgeway, Northgate need none
    # follow the hook: standardise that dataset (map, then units); the units event must complete the mission
    header = data[picked[0]][1]
    from src.standardise import headers as std_headers
    ctx.state["mappings"] = [Mapping(c, s.concept, s.unit) for c, s in std_headers.suggest_columns(header).items()]
    monkeypatch.setattr(store, "load_mappings", lambda cur, ds: ctx.state["mappings"])
    form = {f"unit__{m.column}": m.unit for m in ctx.state["mappings"] if m.concept in ("pfoa", "pfos")}
    r = ctx.post(f"/standardise/{picked[0]}/units", data=form)
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/standardise/{picked[0]}/issues"), flashed(ctx)
    ev = next(e for e in events if e.event == "standardise.units_harmonised")
    assert ev.technical["converted_values"] >= 1


# ---- ambiguous dates and commas are asked about, never guessed --------------------------------------------

def ambiguous_dataset(ctx, monkeypatch):
    rows = [["03/04/2021"], ["05/06/2021"], ["2021-07-08"]]
    monkeypatch.setattr(store, "read_dataset", lambda cur, source, user: ("pat_no", ["dob"], ["h1", "h2", "h3"], rows))
    ctx.state["mappings"] = [Mapping("dob", "birth_date")]


def test_the_issues_page_asks_day_first_or_month_first(ctx, monkeypatch):
    ambiguous_dataset(ctx, monkeypatch)
    html = ctx.get("/standardise/7/issues").get_data(as_text=True)
    assert 'name="d:dob:ambiguous_date"' in html and 'value="day_first"' in html
    assert 'value="month_first"' in html and "Day first" in html and "Month first" in html


def test_an_unanswered_date_question_creates_nothing_and_an_answer_does(ctx, monkeypatch, events):
    ambiguous_dataset(ctx, monkeypatch)
    r = ctx.post("/standardise/7/issues", data={})
    assert r.status_code == 400 and not ctx.state["created"] and not events
    r = ctx.post("/standardise/7/issues", data={"d:dob:ambiguous_date": "month_first"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/result/99")
    outcome = ctx.state["created"][0]["outcome"]
    assert [row[0] for row in outcome.rows] == ["2021-03-04", "2021-05-06", "2021-07-08"]
    assert outcome.report["columns"][0]["date_order"] == {"order": "mdy", "how": "chosen"}


# ---- attribution -------------------------------------------------------------------------------------------

def stored_report(monkeypatch):
    analysis = pipeline.analyse(HEADER, ROWS, SUGGESTED)
    out = pipeline.apply(analysis, SUGGESTED, {g.key: "missing" for g in analysis.groups.values()}, "pat_no")
    monkeypatch.setattr(store, "load_report", lambda cur, ds, user: (3, out.report, out.dictionary))


def test_the_result_page_credits_the_ontologies_whose_identifiers_it_shows(ctx, monkeypatch):
    stored_report(monkeypatch)
    html = ctx.get("/standardise/result/7").get_data(as_text=True)
    assert "ChEBI (CC BY 4.0)" in html and "UBERON (CC BY 3.0)" in html
    assert "Term identifiers from" in html and 'href="/standardise/result/7/dictionary.csv"' in html


def test_the_dictionary_export_carries_the_credit_line_and_the_loinc_notice(ctx, monkeypatch):
    from src.standardise import concepts as concept_dictionary
    stored_report(monkeypatch)
    monkeypatch.setattr(concept_dictionary, "loinc_notice", lambda: "LOINC NOTICE TEST")
    r = ctx.get("/standardise/result/7/dictionary.csv")
    text = r.get_data(as_text=True)
    assert r.status_code == 200 and r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"]
    lines = text.splitlines()
    assert lines[0].startswith("# Term identifiers from ChEBI (CC BY 4.0)") and "# LOINC NOTICE TEST" in lines
    assert any(l.startswith("column,") for l in lines) and "CHEBI:" in text


def test_the_dataset_is_locked_before_its_rows_are_read(ctx):
    ctx.post("/standardise/7/issues", data={"d:PFOAnmolL:negative": "missing", "d:PFOSnmolL:negative": "missing"})
    assert ctx.state["order"][:2] == ["lock", "read"]
