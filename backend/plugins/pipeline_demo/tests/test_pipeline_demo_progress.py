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
