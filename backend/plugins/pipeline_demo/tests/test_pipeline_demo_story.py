"""Story files: loading, validation and mission matching."""
import textwrap

import pytest

from plugins.pipeline_demo.story import StoryError, load_story, load_stories, mission_matches

VALID = textwrap.dedent("""
    slug: test
    title: Test story
    dataset: test_dataset
    premise: A test.
    acts:
      - slug: intake
        title: The spreadsheets arrive
        pillar: intake
        missions:
          - slug: load-data
            title: Load the data
            kind: main
            minutes: 1
            briefing: Load it.
            hints: [Open Upload.]
            complete_when:
              event: intake.dataset_loaded
              where: {rows: {gte: 1}}
          - slug: peek
            title: Peek
            kind: side
            minutes: 0.5
            briefing: Look.
            local_only: true
            complete_when: {event: intake.pseudonyms_viewed}
      - slug: fair
        title: Make it findable
        pillar: fair
        missions:
          - slug: score
            title: Reach 80
            kind: main
            minutes: 2
            briefing: Score it.
            complete_when:
              event: fair.score_computed
              where: {score: {gte: 80}, standard: {in: [datacite]}}
""")


def write(tmp_path, text, name="s.yaml"):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_valid_story_loads(tmp_path):
    story = load_story(write(tmp_path, VALID))
    assert story.slug == "test" and len(story.acts) == 2
    m = story.mission("load-data")
    assert m.kind == "main" and m.pillar == "intake" and m.hints == ("Open Upload.",)
    assert story.mission("peek").local_only is True
    assert story.act_of("score").slug == "fair"
    assert [x.slug for x in story.missions()] == ["load-data", "peek", "score"]


@pytest.mark.parametrize(
    "broken, message",
    [
        (VALID.replace("slug: peek", "slug: load-data"), "duplicate mission"),
        (VALID.replace("kind: side", "kind: bonus"), "kind"),
        (VALID.replace("pillar: fair", "pillar: marketing"), "pillar"),
        (VALID.replace("gte: 80", "approx: 80"), "operator"),
        (VALID.replace("kind: main\n        minutes: 2", "kind: side\n        minutes: 2"),
         "no main mission"),
        ("slug: x\n", "missing"),
    ],
)
def test_invalid_stories_are_rejected(tmp_path, broken, message):
    with pytest.raises(StoryError, match=message):
        load_story(write(tmp_path, broken))


def test_mission_matching(tmp_path):
    story = load_story(write(tmp_path, VALID))
    score = story.mission("score")
    assert mission_matches(score, "fair.score_computed", {"score": 85, "standard": "datacite"})
    assert not mission_matches(score, "fair.score_computed", {"score": 79, "standard": "datacite"})
    assert not mission_matches(score, "fair.score_computed", {"standard": "datacite"})
    assert not mission_matches(score, "fair.metadata_saved", {"score": 99, "standard": "datacite"})
    assert mission_matches(story.mission("peek"), "intake.pseudonyms_viewed", {})


def test_load_stories_reads_a_directory(tmp_path):
    write(tmp_path, VALID, "a.yaml")
    stories = load_stories(tmp_path)
    assert list(stories) == ["test"]
