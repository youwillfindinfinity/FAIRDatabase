"""The FAIR pages with stubs, part 1: access, ownership, CSRF, the list and the describe step (no database)."""
import pytest

from plugins.pipeline_demo.catalogue import check_technical
from src.auth import decorators
from src.fair import routes as fair_routes, store
from fair_helpers import IDENT, VALID_FORM, flashed

ALL_GET = ["/fair/", "/fair/7/describe", "/fair/7/score", f"/fair/id/{IDENT}", f"/fair/id/{IDENT}/datacite.xml",
           f"/fair/id/{IDENT}/dataset.jsonld"]
ALL_POST = ["/fair/7/describe", "/fair/7/score", "/fair/7/identifier"]
DATASET_GET = ["/fair/7/describe", "/fair/7/score"]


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
    assert ctx.get("/fair/7/describe").status_code == 200 and ctx.get("/fair/").status_code == 200


def test_someone_elses_dataset_is_a_404_even_for_an_admin_on_every_route(ctx, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "admin")
    monkeypatch.setattr(fair_routes.std_store, "own_dataset", lambda cur, ds, user: None)
    for path in DATASET_GET:
        assert ctx.get(path).status_code == 404
    for path in ALL_POST:
        assert ctx.post(path, data=VALID_FORM).status_code == 404
    assert not ctx.state["saved"] and not ctx.state["minted"] and not ctx.state["scores"]


def test_the_existing_ownership_helper_is_consulted_and_a_refusal_is_a_403(ctx, monkeypatch):
    def refuse(*a):
        raise PermissionError("forbidden")
    monkeypatch.setattr(fair_routes, "assert_can_modify_dataset", refuse)
    assert ctx.get("/fair/7/describe").status_code == 403
    assert all(ctx.post(path).status_code == 403 for path in ALL_POST)


@pytest.mark.parametrize("path", ALL_POST)
def test_every_post_needs_the_csrf_token(ctx, path):
    ctx.application.config["CSRF_ENABLED"] = True
    assert ctx.post(path, data=VALID_FORM).status_code == 400
    assert not ctx.state["saved"] and not ctx.state["scores"] and not ctx.state["minted"]


@pytest.mark.parametrize("path", ALL_GET)
def test_missing_tables_give_a_plain_503_message(ctx, monkeypatch, path):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    r = ctx.get(path)
    assert r.status_code == 503 and "FAIR is not set up on this database yet" in r.get_data(as_text=True)


@pytest.mark.parametrize("path", ALL_POST)
def test_missing_tables_do_not_break_a_post(ctx, monkeypatch, path):
    monkeypatch.setattr(store, "tables_ready", lambda cur: False)
    assert ctx.post(path, data=VALID_FORM).status_code == 503


def test_a_database_error_is_a_fixed_message_and_a_rollback_never_the_exception_text(ctx, monkeypatch, events, caplog):
    def boom(*a, **k):
        raise RuntimeError("connection lost at /srv/secret/path with typed-secret-title")
    monkeypatch.setattr(store, "save_metadata", boom)
    r = ctx.post("/fair/7/describe", data=VALID_FORM)
    assert r.status_code == 302 and r.headers["Location"].endswith("/fair/") and ctx.db.rollbacks == 1
    assert any("Something went wrong" in m for m in flashed(ctx)) and not any("secret" in m for m in flashed(ctx))
    assert not events
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text and "Traceback" not in caplog.text


def test_the_index_lists_datasets_with_their_score_labelled_a_self_assessment(ctx):
    html = ctx.get("/fair/").get_data(as_text=True)
    assert "61 of 100 (self-assessment)" in html and 'data-guide="fair-dataset"' in html and "/fair/7/describe" in html


# ---- describe ---------------------------------------------------------------------------------------------------

def test_the_describe_page_has_the_form_the_licence_choice_and_the_guide_hooks_in_black_on_white(ctx):
    html = ctx.get("/fair/7/describe").get_data(as_text=True)
    for name in ("title", "publisher", "publication_year", "description", "subjects", "language", "creator_name_0",
                 "related_id_0", "funding_funder_0", "provenance", "community_standard", "access", "licence",
                 "access_conditions", "access_contact"):
        assert f'name="{name}"' in html
    assert 'name="csrf_token"' in html and "CC-BY-4.0" in html
    for hook in ("fair-describe-form", "fair-licence", "fair-save-metadata", "fair-to-score"):
        assert f'data-guide="{hook}"' in html
    assert "color:#111" in html and "background:#fff" in html


def test_saving_stores_the_metadata_commits_then_emits_the_event_with_counts_only(ctx, events):
    marker = "UNIQUE-TYPED-TEXT-9876"
    form = dict(VALID_FORM, title="PFAS " + marker)
    r = ctx.post("/fair/7/describe", data=form)
    assert r.status_code == 302 and r.headers["Location"].endswith("/fair/7/score")
    assert ctx.state["saved"][0].title.endswith(marker) and ctx.db.commits == 1
    ev = next(e for e in events if e.event == "fair.metadata_saved")
    assert ev.technical == {"dataset_id": 7, "filled_fields": 7} and ev.pillar == "fair"
    assert check_technical(ev.event, ev.technical) == []
    assert marker not in ev.plain and not any(marker in m for m in flashed(ctx))


def test_the_mission_condition_is_met_with_three_fields(ctx, events):
    ctx.post("/fair/7/describe", data={"title": "T", "description": "d", "subjects": "a"})
    ev = next(e for e in events if e.event == "fair.metadata_saved")
    assert ev.technical["filled_fields"] == 3


def test_invalid_input_saves_nothing_emits_nothing_and_never_echoes_the_error_with_the_input(ctx, events):
    bad = dict(VALID_FORM, publication_year="1500", creator_orcid_0="nope")
    r = ctx.post("/fair/7/describe", data=bad)
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "Nothing was saved" in html and "publication year must be between" in html
    assert not ctx.state["saved"] and not events and ctx.db.commits == 0
    assert 'value="1500"' in html            # the form keeps what was typed (escaped), so nothing is lost


def test_typed_html_is_escaped_in_the_form(ctx):
    ctx.post("/fair/7/describe", data=dict(VALID_FORM, title="<script>alert(1)</script>"))
    assert b"<script>alert(1)</script>" not in ctx.get("/fair/7/describe").data


def test_a_failed_validation_before_any_save_keeps_old_data(ctx):
    ctx.post("/fair/7/describe", data=VALID_FORM)
    saved_before = ctx.state["metadata"]
    ctx.post("/fair/7/describe", data=dict(VALID_FORM, title="x" * 400))
    assert ctx.state["metadata"] is saved_before
