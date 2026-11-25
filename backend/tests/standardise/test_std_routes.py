"""Standardise pages, part 1: access, the list, the mapping step and the term search (no database)."""
import pytest

from src.auth import decorators
from src.standardise import concepts as concept_dictionary, ols, routes as std_routes, store
from src.standardise.pipeline import Mapping
from std_helpers import HEADER, SUGGESTED, flashed, form_for_suggestions


# ---- access -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/standardise/", "/standardise/7/map", "/standardise/search?q=water"])
def test_anonymous_is_sent_away(ctx, path):
    assert ctx.application.test_client().get(path).status_code == 302


@pytest.mark.parametrize("role", ["visualizer", "accessor"])
@pytest.mark.parametrize("path", ["/standardise/", "/standardise/7/map"])
def test_other_roles_are_refused(ctx, monkeypatch, role, path):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    assert ctx.get(path).status_code == 403


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_admin_curator_and_tester_may_use_it(ctx, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    assert ctx.get("/standardise/7/map").status_code == 200


def test_someone_elses_dataset_is_a_404_even_for_an_admin(ctx, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    monkeypatch.setattr(store, "own_dataset", lambda cur, ds, user: None)
    assert ctx.get("/standardise/7/map").status_code == 404
    assert ctx.post("/standardise/7/map", data={}).status_code == 404


def test_the_existing_ownership_helper_is_consulted_and_a_refusal_is_a_403(ctx, monkeypatch):
    def refuse(*a):
        raise PermissionError("forbidden")
    monkeypatch.setattr(std_routes, "assert_can_modify_dataset", refuse)
    assert ctx.get("/standardise/7/map").status_code == 403


@pytest.mark.parametrize("path", ["/standardise/7/map"])
def test_every_post_needs_the_csrf_token(ctx, path):
    ctx.application.config["CSRF_ENABLED"] = True
    assert ctx.post(path, data={}).status_code == 400


# ---- tables missing, database errors: a plain message, never a 500 --------------------------------------

@pytest.mark.parametrize("path", ["/standardise/", "/standardise/7/map"])
def test_missing_tables_give_a_plain_message(ctx, monkeypatch, path):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    r = ctx.get(path)
    assert r.status_code == 503 and "not set up on this database yet" in r.get_data(as_text=True)


def test_missing_tables_do_not_break_a_post(ctx, monkeypatch):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    assert ctx.post("/standardise/7/map", data=form_for_suggestions()).status_code == 503


def test_a_database_error_is_a_message_and_a_rollback_not_a_500(ctx, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("connection lost")
    monkeypatch.setattr(store, "read_header", boom)
    r = ctx.get("/standardise/7/map")
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/")
    assert ctx.db.rollbacks == 1 and any("Something went wrong" in m for m in flashed(ctx))
    assert not any("connection lost" in m for m in flashed(ctx))


def test_a_wide_dataset_is_a_plain_message(ctx, monkeypatch):
    def wide(*a, **k):
        raise store.DatasetProblem("Datasets wider than 1,200 columns cannot be standardised yet.")
    monkeypatch.setattr(store, "read_header", wide)
    r = ctx.get("/standardise/7/map")
    assert r.status_code == 302 and any("1,200 columns" in m for m in flashed(ctx))


def test_the_index_lists_datasets(ctx, monkeypatch):
    monkeypatch.setattr(store, "list_datasets", lambda cur, user: [
        {"id": 7, "main_table": "pfas_a", "description": "Demo", "version_id": 99, "versions": 1, "is_version": False},
        {"id": 99, "main_table": "pfas_a_std", "description": "", "version_id": None, "versions": 0, "is_version": True}])
    html = ctx.get("/standardise/").get_data(as_text=True)
    assert "pfas_a" in html and "/standardise/7/map" in html and "/standardise/result/99" in html
    assert 'data-guide="standardise-dataset"' in html


# ---- step 1: the mapping --------------------------------------------------------------------------------

def test_the_map_page_shows_every_column_with_its_suggestion_in_black_on_white(ctx):
    html = ctx.get("/standardise/7/map").get_data(as_text=True)
    for column in HEADER:
        assert f'name="concept__{column}"' in html
    assert 'value="pfoa" selected' in html and "PFOA concentration (CHEBI:" in html
    assert 'data-guide="map-table"' in html and 'data-guide="save-mapping"' in html and 'name="csrf_token"' in html
    assert "color:#111" in html and "background:#fff" in html
    assert 'data-guide="next-units"' in html           # a mapping is already saved in this fixture


def test_saving_the_mapping_stores_it_and_emits_the_event(ctx, events):
    r = ctx.post("/standardise/7/map", data=form_for_suggestions())
    assert r.status_code == 302 and r.headers["Location"].endswith("/standardise/7/units")
    saved = ctx.state["saved"][0]
    assert {m.column: m.concept for m in saved} == {m.column: m.concept for m in SUGGESTED}
    assert next(m for m in saved if m.concept == "pfoa").unit == "nmol/L"        # read from the header
    assert all(m.source == "dictionary" for m in saved) and ctx.db.commits == 1
    ev = next(e for e in events if e.event == "standardise.mapping_saved")
    assert ev.technical == {"dataset_id": 7, "mapped_columns": len(SUGGESTED), "unmapped_columns": len(HEADER) - len(SUGGESTED)}
    assert ev.pillar == "standardisation" and "pfoa" not in ev.plain.lower()


def test_changing_a_suggestion_is_recorded_as_the_users_choice(ctx):
    data = form_for_suggestions()
    column = next(m.column for m in SUGGESTED if m.concept == "pfos")
    data[f"concept__{column}"] = "pfoa"
    data[f"concept__{next(m.column for m in SUGGESTED if m.concept == 'pfoa')}"] = ""
    ctx.post("/standardise/7/map", data=data)
    assert next(m for m in ctx.state["saved"][0] if m.column == column).source == "user"


def test_the_same_concept_twice_is_refused_with_a_message(ctx, events):
    data = form_for_suggestions()
    data[f"concept__{next(m.column for m in SUGGESTED if m.concept == 'pfos')}"] = "pfoa"
    r = ctx.post("/standardise/7/map", data=data)
    assert r.status_code == 400 and "can be used once" in r.get_data(as_text=True)
    assert not ctx.state["saved"] and not events


def test_an_unknown_concept_is_refused(ctx):
    data = form_for_suggestions()
    data[f"concept__{HEADER[0]}"] = "not_a_concept"
    assert ctx.post("/standardise/7/map", data=data).status_code == 400


def custom_form(code="CHEBI:15377", label="water"):
    data = form_for_suggestions()
    column = next(m.column for m in SUGGESTED if m.concept == "person_name")
    data.update({f"concept__{column}": "custom", f"custom_code__{column}": code, f"custom_label__{column}": label})
    return data, column


def saved_custom(ctx, column):
    return next(m for m in ctx.state["saved"][0] if m.column == column)


def test_a_searched_term_that_matches_the_ontology_exactly_is_saved_as_verified(ctx, monkeypatch):
    checked = []
    monkeypatch.setattr(ols, "verify", lambda code, label: checked.append((code, label)) or True)
    data, column = custom_form()
    assert ctx.post("/standardise/7/map", data=data).status_code == 302
    m = saved_custom(ctx, column)
    assert (m.concept, m.code, m.label, m.source, m.verified) == ("custom", "CHEBI:15377", "water", "ols", True)
    assert checked == [("CHEBI:15377", "water")]


def test_a_typed_pair_that_does_not_match_is_saved_as_the_users_own_and_unverified(ctx, monkeypatch):
    monkeypatch.setattr(ols, "verify", lambda code, label: False)
    data, column = custom_form("CHEBI:99999999", "water")
    assert ctx.post("/standardise/7/map", data=data).status_code == 302
    m = saved_custom(ctx, column)
    assert (m.source, m.verified) == ("user", False)
    assert any("unverified" in msg for msg in flashed(ctx))


def test_a_searched_term_saved_offline_is_unverified(ctx, monkeypatch):
    monkeypatch.setattr(ols, "verify", lambda code, label: None)
    data, column = custom_form()
    ctx.post("/standardise/7/map", data=data)
    m = saved_custom(ctx, column)
    assert (m.source, m.verified) == ("user", False)


def test_the_loinc_notice_is_shown_on_the_map_page(ctx, monkeypatch):
    monkeypatch.setattr(concept_dictionary, "loinc_notice", lambda: "LOINC NOTICE TEST")
    assert "LOINC NOTICE TEST" in ctx.get("/standardise/7/map").get_data(as_text=True)


@pytest.mark.parametrize("code, label", [("", "water"), ("CHEBI:15377", ""), ("not a code", "water")])
def test_a_searched_term_without_a_valid_identifier_is_refused(ctx, code, label):
    data = form_for_suggestions()
    column = HEADER[0]
    data.update({f"concept__{column}": "custom", f"custom_code__{column}": code, f"custom_label__{column}": label})
    assert ctx.post("/standardise/7/map", data=data).status_code == 400


def test_the_search_endpoint_answers_online(ctx, monkeypatch):
    hit = {"code": "CHEBI:15377", "label": "water", "ontology": "chebi"}
    monkeypatch.setattr(ols, "search", lambda term: [hit])
    assert ctx.get("/standardise/search?q=water").get_json() == {"online": True, "hits": [hit]}


def test_the_search_endpoint_falls_back_to_the_dictionary_when_offline(ctx, monkeypatch):
    def offline(term):
        raise ols.OlsOffline("down")
    monkeypatch.setattr(ols, "search", offline)
    body = ctx.get("/standardise/search?q=water").get_json()
    assert body["online"] is False and body["hits"] == [] and "built-in dictionary" in body["notice"]


def test_the_search_endpoint_refuses_a_bad_term(ctx):
    r = ctx.get("/standardise/search?q=a")
    assert r.status_code == 400 and r.get_json()["hits"] == []
