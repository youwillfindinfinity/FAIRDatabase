"""Walk the Show me steps of the unit mission on the real templates: every step has a target and every
step that asks for a click has something clickable at that moment (no disabled link)."""
import re

from plugins.pipeline_demo.story import load_stories
from std_helpers import SUGGESTED

PAGE = {"map-table": "map", "ols-search": "map", "save-mapping": "map", "next-units": "map",
        "units-table": "units", "save-units": "units", "next-issues": "units",
        "issues-table": "issues", "save-issues": "issues"}
CLICKABLE = ("a", "button", "select", "input")


def tag_of(html, hook):
    m = re.search(r"<(\w+)[^>]*data-guide=\"" + re.escape(hook) + r"\"[^>]*>", html)
    return (m.group(1), m.group(0)) if m else (None, "")


def walk(ctx, slug):
    saved = False                        # Harbourview's mapping is usually not saved when the unit mission starts
    for step in load_stories()["pfas"].mission(slug).guide:
        hook = step.target.split(":", 1)[1]
        if hook == "standardise":
            continue                     # the board link, covered by the board tests
        ctx.state["mappings"] = list(SUGGESTED) if saved else []
        html = ctx.get(f"/standardise/7/{PAGE[hook]}").get_data(as_text=True)
        tag, text = tag_of(html, hook)
        assert tag, (step.target, "not on the page")
        if step.action != "look":
            assert tag in CLICKABLE and "aria-disabled" not in text, (step.target, text)
        saved = saved or hook == "save-mapping"


def test_the_unit_mission_can_be_followed_from_an_unmapped_dataset(ctx):
    walk(ctx, "harmonise-units")


def test_the_mapping_mission_and_the_value_mission_can_be_followed(ctx):
    walk(ctx, "map-terms")
    ctx.state["mappings"] = list(SUGGESTED)
    for step in load_stories()["pfas"].mission("impossible-values").guide:
        hook = step.target.split(":", 1)[1]
        html = ctx.get(f"/standardise/7/{PAGE[hook]}").get_data(as_text=True)
        assert tag_of(html, hook)[0], step.target
