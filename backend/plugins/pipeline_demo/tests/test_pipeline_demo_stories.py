"""The shipped stories load, and only use events from the catalogue."""
from plugins.pipeline_demo.catalogue import EVENTS
from plugins.pipeline_demo.story import load_stories


def test_shipped_stories_load():
    stories = load_stories()
    assert "pfas" in stories
    pfas = stories["pfas"]
    assert [a.pillar for a in pfas.acts] == [
        "intake", "standardisation", "fair", "gdpr", "fl", "finale",
    ]
    main_minutes = sum(m.minutes for m in pfas.missions() if m.kind == "main")
    assert 20 <= main_minutes <= 25


def test_every_story_event_is_in_the_catalogue():
    for story in load_stories().values():
        for mission in story.missions():
            assert mission.event in EVENTS, f"{story.slug}/{mission.slug}: {mission.event}"
            fields = EVENTS[mission.event]["fields"]
            for cond in mission.conditions:
                assert cond.field in fields, f"{mission.slug}: {cond.field} not in {fields}"


def test_catalogue_pillars_match_the_kernel():
    from kernel.trace import PILLARS

    assert {e["pillar"] for e in EVENTS.values()} <= set(PILLARS)
