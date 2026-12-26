"""Show me arrows: story format, state API, template hooks and overlay markup (no database)."""
import os
import re
import secrets
import uuid
from pathlib import Path

import pytest
import yaml

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from plugins.pipeline_demo import routes as demo_routes
from plugins.pipeline_demo.story import GuideStep, StoryError, load_stories, load_story
from src.auth import decorators

PLUGIN = Path(__file__).resolve().parents[1]
FRONTEND = PLUGIN.parents[2] / "frontend" / "templates"


def story_file(tmp_path, guide=None, *, raw_guide=None):
    mission = {
        "slug": "m1", "title": "T", "kind": "main", "minutes": 1, "briefing": "B",
        "complete_when": {"event": "intake.dataset_loaded"},
    }
    if guide is not None:
        mission["guide"] = guide
    if raw_guide is not None:
        mission["guide"] = raw_guide
    data = {"slug": "s", "title": "S", "premise": "P", "dataset": "d",
            "acts": [{"slug": "a1", "title": "A", "pillar": "intake", "missions": [mission]}]}
    p = tmp_path / "s.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    return p


def step(**kw):
    base = {"page": "/demo/board", "target": "#pd-hint-btn", "say": "Press it."}
    base.update(kw)
    return base


def test_valid_guide_parses_with_defaults(tmp_path):
    p = story_file(tmp_path, [step(), step(target="guide:load-data", action="type", value="age")])
    m = load_story(p).missions()[0]
    assert all(isinstance(s, GuideStep) for s in m.guide)
    first, second = m.guide
    assert first.action == "click" and first.value is None
    assert first.selector == "#pd-hint-btn"
    assert second.selector == '[data-guide="load-data"]' and second.value == "age"


def test_look_action_is_valid_without_a_value(tmp_path):
    m = load_story(story_file(tmp_path, [step(action="look")])).missions()[0]
    assert m.guide[0].action == "look"


@pytest.mark.parametrize("bad", [
    {"say": None},
    {"say": "x" * 141},
    {"say": "  "},
    {"page": "demo/board"},
    {"page": "/demo board"},
    {"page": "//evil.com"},
    {"page": "/x\n"},
    {"page": "/\\evil.com"},
    {"target": "div.x"},
    {"target": "guide:Bad"},
    {"action": "drag"},
    {"action": "click", "value": "x"},
    {"action": "look", "value": "x"},
    {"action": "type", "value": "x" * 81},
    {"action": "type", "value": 3},
])
def test_invalid_step_is_rejected_with_its_place(tmp_path, bad):
    s = step()
    for k, v in bad.items():
        if v is None:
            s.pop(k)
        else:
            s[k] = v
    with pytest.raises(StoryError) as exc:
        load_story(story_file(tmp_path, [s]))
    msg = str(exc.value)
    assert "s.yaml" in msg and "a1" in msg and "m1" in msg and "guide step 1" in msg


def test_too_many_steps_and_non_list_are_rejected(tmp_path):
    with pytest.raises(StoryError):
        load_story(story_file(tmp_path, [step() for _ in range(9)]))
    assert len(load_story(story_file(tmp_path, [step() for _ in range(8)])).missions()[0].guide) == 8
    with pytest.raises(StoryError):
        load_story(story_file(tmp_path, raw_guide={"page": "/"}))
    with pytest.raises(StoryError):
        load_story(story_file(tmp_path, raw_guide=["not a mapping"]))


def test_mission_without_guide_has_none(tmp_path):
    assert load_story(story_file(tmp_path)).missions()[0].guide == ()


# --- state API and board -------------------------------------------------------

class DB:
    def cursor(self): raise AssertionError("no queries expected")
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


@pytest.fixture
def client(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(demo_routes.loading, "session_datasets", lambda db, sid: [])
    monkeypatch.setattr(demo_routes.datasets_generate, "ensure_materialised", lambda key: [])
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = str(uuid.uuid4()), "u@test.com"
        s["demo_session_id"] = 1
    return c


def _pfas_context(completed):
    return lambda: ({"id": 1, "mode": "local"}, load_stories()["pfas"], set(completed))


def test_state_carries_resolved_guide_steps(client, monkeypatch):
    monkeypatch.setattr(demo_routes, "_session_context", _pfas_context([]))
    cur = client.get("/demo/api/state").get_json()["current"]
    assert cur["slug"] == "load-data"
    first = cur["guide"][0]
    assert set(first) == {"page", "selector", "say", "action", "value"}
    assert first["selector"] == '[data-guide="current-mission"]' and first["action"] == "look"
    assert first["value"] is None


def test_state_has_empty_guide_for_a_mission_without_steps(client, monkeypatch):
    story = load_stories()["pfas"]
    done = [m.slug for m in story.missions() if m.kind == "main" and m.slug != "find-identifiers"][:1]
    ctx = _pfas_context(done)
    monkeypatch.setattr(demo_routes, "_session_context", ctx)
    cur = client.get("/demo/api/state").get_json()["current"]
    if cur is not None and not story.mission(cur["slug"]).guide:
        assert cur["guide"] == []
    # direct check on the helper, independent of story contents
    from plugins.pipeline_demo.story import Mission
    bare = Mission("x", "t", "intake", "main", 1.0, "b", (), "e.v", ())
    assert demo_routes._guide_json(bare) == []


def test_overlay_and_hooks_render_on_the_board(client, monkeypatch):
    monkeypatch.setattr(demo_routes, "_session_context", _pfas_context([]))
    html = client.get("/demo/board").get_data(as_text=True)
    for needle in ('id="pd-overlay"', 'id="pd-hint-btn"', 'id="pd-drawer-btn"', 'id="pd-guide-btn"',
                   'data-guide="current-mission"', 'data-guide="acts"'):
        assert needle in html, needle


# --- shipped stories point at things that exist --------------------------------

def _template_text():
    out = []
    for root in (PLUGIN / "templates", FRONTEND, PLUGIN.parent / "horizontal_fl" / "templates"):
        for p in root.rglob("*.html"):
            out.append(p.read_text(encoding="utf-8"))
    return "\n".join(out)


def _all_steps():
    for story in load_stories().values():
        for m in story.missions():
            for s in m.guide:
                yield story.slug, m.slug, s


def test_every_guide_target_exists_in_a_template():
    text = _template_text()
    seen = 0
    for story, mission, s in _all_steps():
        seen += 1
        if s.target.startswith("guide:"):
            assert f'data-guide="{s.target[6:]}"' in text, (story, mission, s.target)
        else:
            assert f'id="{s.target[1:]}"' in text, (story, mission, s.target)
    assert seen > 0


def test_every_guide_page_is_a_route_prefix():
    app = app_module.create_app()
    rules = [r.rule for r in app.url_map.iter_rules()]
    for story, mission, s in _all_steps():
        assert any(r.startswith(s.page) for r in rules), (story, mission, s.page)


def test_overlay_template_has_the_required_pieces():
    html = (PLUGIN / "templates" / "pipeline_demo" / "_overlay.html").read_text(encoding="utf-8")
    for needle in ('id="pd-guide-btn"', "aria-pressed", "prefers-reduced-motion", "pointer-events: none",
                   "sessionStorage", "textContent", "pd-guide-on", 'id="pd-guide-live"', 'aria-live="polite"'):
        assert needle in html, needle
    assert "toast(step.say)" not in html and "isOpen()" in html
    assert "<script src=" not in html and "innerHTML" not in html
    assert not re.search(r"\r", html)


# --- side missions and the no-guide message ------------------------------------

def test_state_lists_side_mission_guides_of_the_current_act(client, monkeypatch):
    monkeypatch.setattr(demo_routes, "_session_context", _pfas_context([]))
    data = client.get("/demo/api/state").get_json()
    side = data["side_guides"]
    assert [s["mission"] for s in side] == ["hashed-ids"]
    assert side[0]["title"] and side[0]["steps"][0]["selector"] == "#pd-drawer-btn"
    assert set(side[0]["steps"][0]) == {"page", "selector", "say", "action", "value"}


def test_side_guides_skip_finished_side_missions(client, monkeypatch):
    monkeypatch.setattr(demo_routes, "_session_context", _pfas_context(["hashed-ids"]))
    assert client.get("/demo/api/state").get_json()["side_guides"] == []


def test_overlay_has_the_no_guide_sentence_and_side_prefix():
    html = (PLUGIN / "templates" / "pipeline_demo" / "_overlay.html").read_text(encoding="utf-8")
    assert ("No step-by-step guide for this mission yet: the tools for this part of the demo "
            "are still being built.") in html
    assert "Side mission: " in html and "current-mission" in html
