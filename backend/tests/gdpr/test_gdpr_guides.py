"""Act 4 Show me: a walk through the board and the GDPR pages on the generated PFAS data, finding a usable element for every
guide step of the three GDPR missions, and checking that each mission completes on what the pages emit (no database)."""
from html.parser import HTMLParser

import pytest

from kernel import trace
from plugins.pipeline_demo import loading, routes as demo_routes
from plugins.pipeline_demo.catalogue import check_technical
from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.story import load_stories, mission_matches
from src.privacy import gdpr_store as store
from gdpr_helpers import USER

STORY = load_stories()["pfas"]
QI = ["birth_date", "postcode", "delivery_date"]
FORM = {"qi": QI, "sensitive": ["infant_shannon_12m"], "k": "5"}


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


@pytest.fixture
def walk(ctx, monkeypatch, tmp_path):
    monkeypatch.setattr(generate, "DATASETS_DIR", tmp_path)
    generate._verified.clear()
    done = {"load-data", "find-identifiers", "map-terms", "harmonise-units", "describe"}
    monkeypatch.setattr(demo_routes, "_session_context",
                        lambda: ({"id": 9, "mode": "local", "story_slug": "pfas"}, STORY, done))
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(loading, "session_datasets", lambda db, sid: [
        {"site": "Harbourview Clinic", "role": "main", "table_name": "u", "dataset_id": 6, "first_table": "u_p1"}])
    monkeypatch.setattr(loading, "standardised_versions", lambda db, sid: {6: 7})        # dataset 7 is the standardised copy
    monkeypatch.setattr(loading, "unit_conversion_dataset", lambda *a: None)
    monkeypatch.setattr(loading, "fair_scores", lambda db, owner, ids: {})
    monkeypatch.setattr(loading, "protected_copies", lambda db, owner, ids: {7: 99} if ctx.state["protection"] else {})
    with ctx.session_transaction() as s:
        s["demo_session_id"] = 9
    return ctx


def collect(c):
    pages = {}

    def get(path, **kw):
        r = c.get(path, **kw)
        assert r.status_code == 200, (path, r.status_code)
        pages.setdefault(path.split("?")[0], []).append(r.get_data(as_text=True))

    get("/demo/board")
    get("/gdpr/")
    get("/gdpr/7/risk")                                              # before measuring
    assert c.post("/gdpr/7/risk", data=FORM).status_code == 302
    get("/gdpr/7/risk")                                              # after: the diagram and the link to protect
    get("/gdpr/7/protect")                                           # the suggested plan
    from src.privacy import generalise
    plan = c.get("/gdpr/7/protect").get_data(as_text=True)
    assert "reaches k = 5" in plan
    levels = {}
    import re
    for col in QI:
        levels[f"level__{col}"] = re.search(rf'name="level__{col}".*?<option value="(\d)" selected', plan, re.S).group(1)
    assert c.post("/gdpr/7/protect", data={**FORM, "action": "create", **levels}).status_code == 302
    made = c.state["created"][0]
    c.state["protection"] = {"source": 7, "plan": made["plan"], "dropped": made["dropped"], "k_target": 5,
                             "k_achieved": made["k_achieved"], "rows_in": 400, "rows_suppressed": 400 - sum(made["keep"]),
                             "classes": made["classes"], "p29_before": made["p29_before"], "p29_after": made["p29_after"], "at": None}
    get("/gdpr/protected/99")
    get("/gdpr/7/noise")
    r = c.post("/gdpr/7/noise", data={"epsilon": "1", "col": ["bmi"], "lo__bmi": "10", "hi__bmi": "80", "action": "apply"})
    assert r.status_code == 200
    pages.setdefault("/gdpr/7/noise", []).append(r.get_data(as_text=True))
    get("/demo/board")                                               # now with the protected copy
    return pages


def test_every_step_of_the_three_gdpr_missions_finds_a_usable_target_on_its_pages(walk):
    pages = collect(walk)
    for slug in ("find-risk", "protect", "play-epsilon"):
        mission = STORY.mission(slug)
        assert 1 < len(mission.guide) <= 8, slug
        for step in mission.guide:
            name = step.target.split(":", 1)[1]
            found = [el for path, htmls in pages.items() if path.startswith(step.page) for html in htmls
                     for el in hooks(html).get(name, [])]
            assert found, (slug, step.target)
            if step.action == "click":
                assert any(clickable(tag, attrs) for tag, attrs in found), (slug, step.target, found)


def test_the_three_missions_complete_on_what_the_pages_emit(walk):
    got = []
    trace.add_listener(got.append)
    try:
        collect(walk)
    finally:
        trace.remove_listener(got.append)
    by = {e.event: e for e in got}
    for slug, event in (("find-risk", "gdpr.risk_assessed"), ("protect", "gdpr.k_anonymity_reached"),
                        ("play-epsilon", "gdpr.noise_applied")):
        ev = by[event]
        assert check_technical(ev.event, ev.technical) == [], event
        assert mission_matches(STORY.mission(slug), ev.event, ev.technical), slug
    assert by["gdpr.k_anonymity_reached"].technical["k"] >= 5 and by["gdpr.risk_assessed"].technical["k"] == 1


def test_the_default_plan_on_the_generated_data_removes_few_rows_and_the_numbers_are_the_documented_ones(walk):
    collect(walk)
    made = walk.state["created"][0]
    assert sum(made["keep"]) == 364 and made["k_achieved"] >= 5 and len(made["rows"]) == 364      # Harbourview: 36 of 400 removed
    assert made["dropped"] == sorted(set(made["dropped"])) and "person_name" in made["dropped"] and "birth_date" in made["dropped"]
    assert made["p29_before"] == 0.0 and made["p29_after"] is not None and made["p29_after"] > 0
    from gdpr_helpers import PATIENTS
    assert made["patients"] == PATIENTS and len(made["patients"]) == 400


def test_the_page_never_shows_a_row_of_the_data(walk):
    from gdpr_helpers import ROWS
    pages = collect(walk)
    text = " ".join(h for hs in pages.values() for h in hs)
    for row in ROWS[:50]:
        assert row[0] not in text and row[2] not in text            # names and postcodes of the first rows


def test_the_hooks_for_the_board_are_links_and_the_guide_text_names_the_five_dots(walk):
    html = walk.get("/demo/board").get_data(as_text=True)
    found = hooks(html)
    assert found["gdpr"][0][0] == "a" and found["gdpr"][0][1]["href"] == "/gdpr/7/risk" and found["gdpr-noise"][0][1]["href"] == "/gdpr/7/noise"
    assert "fewer than 5 rows" in STORY.mission("find-risk").guide[-1].say


def test_the_protect_mission_finds_every_target_even_when_the_risk_was_never_measured(walk, monkeypatch):
    """Skipped measuring: the risk page has no diagram and no link yet, the protect page may have no plan; every target
    of the mission is still there (a placeholder or a disabled control), so the guide never points at nothing."""
    pages = {}
    for path in ("/demo/board", "/gdpr/7/risk", "/gdpr/7/protect"):
        r = walk.get(path)
        assert r.status_code == 200, path
        pages[path] = hooks(r.get_data(as_text=True))
    assert walk.state["assessment"] is None
    to_protect = pages["/gdpr/7/risk"]["gdpr-to-protect"][0]
    assert to_protect[0] == "span" and to_protect[1]["aria-disabled"] == "true"            # a placeholder, not a link
    for name in ("gdpr-plan", "gdpr-before-after", "gdpr-create"):
        assert name in pages["/gdpr/7/protect"], name
    assert "gdpr" in pages["/demo/board"]


def test_the_targets_are_still_there_when_no_quasi_identifier_is_found_at_all(walk, monkeypatch):
    from src.privacy import gdpr_routes
    monkeypatch.setattr(gdpr_routes, "classify", lambda header, rows: {"direct": [], "quasi": [], "special": [], "other": list(header)})
    html = walk.get("/gdpr/7/protect").get_data(as_text=True)
    found = hooks(html)
    for name in ("gdpr-plan", "gdpr-before-after", "gdpr-create"):
        assert name in found, name
    create = found["gdpr-create"][0]
    assert create[0] == "button" and "disabled" in create[1] and "Measure the risk first" in html           # disabled, with the reason


def test_every_target_of_the_play_epsilon_mission_exists_before_anything_is_released(walk):
    html = walk.get("/gdpr/7/noise").get_data(as_text=True)
    found = hooks(html)
    for step in STORY.mission("play-epsilon").guide[1:]:
        assert step.target.split(":", 1)[1] in found, step.target
