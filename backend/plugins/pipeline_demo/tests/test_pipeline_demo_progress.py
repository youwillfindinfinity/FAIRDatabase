"""Acts unlock in story order; side missions are optional; local-only missions hide when hosted."""
from plugins.pipeline_demo.progress import board_state, newly_completed
from plugins.pipeline_demo.story import Act, Condition, Mission, Story


def m(slug, kind="main", minutes=1.0, event=None, local_only=False, conditions=()):
    return Mission(slug, slug.title(), "intake", kind, minutes, "b", (), event or f"ev.{slug}",
                   conditions, local_only)


STORY = Story(
    "s", "S", "p", "d",
    (
        Act("a1", "Act 1", "intake", (m("load"), m("peek", "side", 0.5, local_only=True))),
        Act("a2", "Act 2", "standardisation", (m("map", minutes=2), m("units", minutes=2))),
        Act("a3", "Act 3", "fair", (m("score", conditions=(Condition("score", "gte", 80),)),)),
    ),
)


def test_only_the_first_act_is_open_at_the_start():
    st = board_state(STORY, set(), "local")
    assert st.unlocked_acts == ("a1",)
    assert st.current_mission == "load"
    assert st.missions_total == 5 and st.missions_done == 0
    assert st.minutes_left_main == 6.0


def test_finishing_all_main_missions_of_an_act_opens_the_next():
    assert board_state(STORY, {"load"}, "local").unlocked_acts == ("a1", "a2")
    st = board_state(STORY, {"load", "map"}, "local")
    assert st.unlocked_acts == ("a1", "a2") and st.current_mission == "units"
    assert board_state(STORY, {"load", "map", "units"}, "local").unlocked_acts == ("a1", "a2", "a3")


def test_side_missions_count_as_badges_and_do_not_block():
    st = board_state(STORY, {"load", "peek"}, "local")
    assert st.badges == 1 and st.unlocked_acts == ("a1", "a2")


def test_local_only_missions_are_left_out_when_hosted():
    st = board_state(STORY, set(), "hosted")
    assert st.missions_total == 4


def test_everything_done():
    st = board_state(STORY, {"load", "peek", "map", "units", "score"}, "local")
    assert st.current_mission is None and st.minutes_left_main == 0


def test_events_complete_only_open_matching_missions():
    assert newly_completed(STORY, set(), "ev.load", {}, "local") == ["load"]
    assert newly_completed(STORY, set(), "ev.map", {}, "local") == []          # act 2 locked
    assert newly_completed(STORY, {"load"}, "ev.load", {}, "local") == []      # already done
    assert newly_completed(STORY, set(), "ev.peek", {}, "hosted") == []        # local only
    done = {"load", "map", "units"}
    assert newly_completed(STORY, done, "ev.score", {"score": 70}, "local") == []
    assert newly_completed(STORY, done, "ev.score", {"score": 90}, "local") == ["score"]


def _two_acts(first_acts_missions):
    return Story("s", "S", "p", "d", (
        Act("a1", "Act 1", "intake", first_acts_missions),
        Act("a2", "Act 2", "fair", (m("next"),)),
    ))


def test_unknown_mode_behaves_like_hosted():
    for mode in ("Hosted", "prod", None):
        assert board_state(STORY, set(), mode).missions_total == 4
        assert newly_completed(STORY, set(), "ev.peek", {}, mode) == []


def test_hosted_current_mission_skips_a_local_only_main():
    story = _two_acts((m("lo", local_only=True), m("hi")))
    assert board_state(story, set(), "local").current_mission == "lo"
    assert board_state(story, set(), "hosted").current_mission == "hi"


def test_only_side_missions_left_means_no_current_mission():
    story = _two_acts((m("load"), m("extra", "side")))
    st = board_state(story, {"load", "next"}, "local")
    assert st.current_mission is None
    assert st.unlocked_acts == ("a1", "a2") and st.badges == 0


def test_stale_slugs_are_ignored():
    st = board_state(STORY, {"ghost"}, "local")
    assert st.missions_done == 0 and st.unlocked_acts == ("a1",)
    assert "ghost" not in st.completed
    assert board_state(STORY, {"ghost", "load"}, "local").missions_done == 1


def test_completion_in_a_locked_act_still_counts_but_does_not_unlock():
    st = board_state(STORY, {"score"}, "local")
    assert st.unlocked_acts == ("a1",) and st.current_mission == "load"
    assert st.missions_done == 1


def test_one_event_does_not_cascade_into_the_next_act():
    story = Story("s", "S", "p", "d", (
        Act("a1", "A1", "intake", (m("one", event="ev.x"),)),
        Act("a2", "A2", "fair", (m("two", event="ev.x"),)),
    ))
    assert newly_completed(story, set(), "ev.x", {}, "local") == ["one"]


def test_one_event_can_complete_several_missions_in_story_order():
    story = _two_acts((m("main1", event="ev.x"), m("side1", "side", event="ev.x")))
    assert newly_completed(story, set(), "ev.x", {}, "local") == ["main1", "side1"]


def test_newly_completed_accepts_an_iterator():
    assert newly_completed(STORY, iter(["load"]), "ev.load", {}, "local") == []
    assert newly_completed(STORY, iter(["load"]), "ev.map", {}, "local") == ["map"]


def test_minutes_left_is_rounded():
    story = Story("s", "S", "p", "d", (
        Act("a1", "A1", "intake", (m("x", minutes=0.1), m("y", minutes=0.2))),))
    assert board_state(story, set(), "local").minutes_left_main == 0.3
