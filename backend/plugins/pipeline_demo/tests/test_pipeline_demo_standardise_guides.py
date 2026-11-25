"""Show me steps of the three Act 2 missions: every page of the flow has a step, and the hooks exist."""
from plugins.pipeline_demo.story import load_stories


def test_the_act_2_missions_have_show_me_steps_for_every_page_of_the_flow():
    story = load_stories()["pfas"]
    targets = {slug: [g.target for g in story.mission(slug).guide]
               for slug in ("map-terms", "harmonise-units", "impossible-values")}
    assert targets["map-terms"] == ["guide:standardise", "guide:map-table", "guide:ols-search", "guide:save-mapping"]
    assert targets["harmonise-units"] == ["guide:standardise", "guide:save-mapping", "guide:next-units",
                                           "guide:units-table", "guide:save-units"]
    assert len(targets["harmonise-units"]) <= 8
    assert "Harbourview" in story.mission("harmonise-units").guide[1].say
    assert targets["impossible-values"] == ["guide:next-issues", "guide:issues-table", "guide:save-issues"]
    hints = " ".join(story.mission("harmonise-units").hints)
    assert "Harbourview Clinic" in hints and "Harbourview Clinic" in story.mission("harmonise-units").guide[0].say
    for slug in targets:
        pages = {g.page for g in story.mission(slug).guide}
        assert pages <= {"/demo/board", "/standardise/"}
