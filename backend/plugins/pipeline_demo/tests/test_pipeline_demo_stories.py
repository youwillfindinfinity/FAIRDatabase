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
        if story.track is not None:          # a track is one module: a few minutes
            continue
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


def test_every_catalogue_event_is_used_by_a_story_or_is_marked_as_drawer_only():
    used = {m.event for s in load_stories().values() for m in s.missions()}
    drawer_only = {e for e, spec in EVENTS.items() if spec.get("drawer_only")}
    assert set(EVENTS) <= used | drawer_only, sorted(set(EVENTS) - used - drawer_only)
    assert drawer_only == {"fl.contract_checked", "fl.round_finished"}          # they feed the drawer, no mission waits for them


def test_every_mission_has_at_least_two_hints():
    for story in load_stories().values():
        for m in story.missions():
            assert len(m.hints) >= 2, f"{story.slug}/{m.slug}"


def test_catalogue_pillars_match_the_kernel():
    assert {e["pillar"] for e in EVENTS.values()} <= set(PILLARS)


GOOD_TRAINING = {
    "task_id": "3f2b8c1e-0000-4000-8000-000000000000", "dataset_id": 1, "kind": "horizontal",
    "status": "completed", "sites": 3, "rounds": 10, "epsilon_spent": 1.5,
}


def test_check_technical_accepts_a_correct_payload():
    from plugins.pipeline_demo.catalogue import check_technical

    assert check_technical("fl.training_finished", GOOD_TRAINING) == []
    assert check_technical("feedback.submitted", {}) == []
    assert check_technical("gdpr.noise_applied", {"dataset_id": 1, "epsilon": 1, "epsilon_per_column": 0.5, "columns": 2, "n": 400}) == []
    assert check_technical("gdpr.noise_applied", {"dataset_id": 1, "epsilon": 1}) != []         # the three new counts are required


def test_check_technical_reports_each_problem_kind():
    from plugins.pipeline_demo.catalogue import check_technical

    def problems(**changes):
        payload = {**GOOD_TRAINING, **changes}
        payload = {k: v for k, v in payload.items() if v is not ...}
        return check_technical("fl.training_finished", payload)

    assert any("unknown event" in p for p in check_technical("nope.nothing", {}))
    assert any("rounds" in p and "missing" in p for p in problems(rounds=...))
    assert any("surprise" in p and "unexpected" in p for p in problems(surprise=1))
    assert any("sites" in p and "type" in p for p in problems(sites=True))
    assert any("rounds" in p and "type" in p for p in problems(rounds="10"))
    assert any("status" in p and "complete" in p for p in problems(status="complete"))


def test_allowed_values_are_str_fields_of_their_event():
    for name, event in EVENTS.items():
        for field, allowed in event.get("values", {}).items():
            assert event["fields"].get(field) is str, f"{name}.{field}"
            assert allowed and all(isinstance(v, str) for v in allowed), name


def test_story_conditions_use_only_allowed_values():
    for story in load_stories().values():
        for m in story.missions():
            allowed_by_field = EVENTS[m.event].get("values", {})
            for cond in m.conditions:
                allowed = allowed_by_field.get(cond.field)
                if allowed is None:
                    continue
                vals = cond.value if cond.op == "in" else [cond.value]
                assert set(vals) <= set(allowed), f"{m.slug}: {cond.field} {vals}"
