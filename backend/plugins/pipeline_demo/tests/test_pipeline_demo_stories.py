"""The shipped stories load, and only use events from the catalogue."""
import re

from kernel.trace import PILLARS
from plugins.pipeline_demo.catalogue import EVENTS
from plugins.pipeline_demo.story import load_stories

TYPES = (int, float, str, bool)


def test_shipped_stories_load():
    stories = load_stories()
    assert "pfas" in stories
    pfas = stories["pfas"]
    assert [a.pillar for a in pfas.acts] == [
        "intake", "standardisation", "fair", "gdpr", "fl", "finale",
    ]


def test_main_minutes_of_every_story_fit_a_session():
    for story in load_stories().values():
        main_minutes = sum(m.minutes for m in story.missions() if m.kind == "main")
        assert 15 <= main_minutes <= 30, f"{story.slug}: {main_minutes}"


def test_catalogue_shape():
    for name, event in EVENTS.items():
        assert re.match(r"^[a-z]+\.[a-z_]+$", name), name
        assert event["pillar"] in PILLARS, name
        assert isinstance(event["fields"], dict), name
        for field, typ in event["fields"].items():
            assert isinstance(field, str) and typ in TYPES, f"{name}.{field}"
        assert set(event["data_fields"]) <= set(event["fields"]), name


def _compatible(typ, op, value):
    if op in ("gt", "gte", "lt", "lte"):
        return typ in (int, float)
    if op == "truthy":
        return typ is bool
    values = value if op == "in" else [value]
    if op == "in" and not isinstance(value, (list, tuple)):
        return False
    for v in values:
        if typ is float:
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        else:
            ok = type(v) is typ
        if not ok:
            return False
    return True


def test_every_story_event_is_in_the_catalogue():
    for story in load_stories().values():
        for act in story.acts:
            for mission in act.missions:
                where = f"{story.slug}/{mission.slug}"
                assert mission.event in EVENTS, f"{where}: {mission.event}"
                event = EVENTS[mission.event]
                assert act.pillar == event["pillar"], where
                for cond in mission.conditions:
                    assert cond.field in event["fields"], f"{where}: {cond.field}"
                    typ = event["fields"][cond.field]
                    assert _compatible(typ, cond.op, cond.value), (
                        f"{where}: {cond.field} {cond.op} {cond.value!r} vs {typ.__name__}"
                    )


def test_every_catalogue_event_is_used_by_a_story():
    used = {m.event for s in load_stories().values() for m in s.missions()}
    assert set(EVENTS) <= used, sorted(set(EVENTS) - used)


def test_every_mission_has_at_least_two_hints():
    for story in load_stories().values():
        for m in story.missions():
            assert len(m.hints) >= 2, f"{story.slug}/{m.slug}"


def test_catalogue_pillars_match_the_kernel():
    assert {e["pillar"] for e in EVENTS.values()} <= set(PILLARS)
