"""Story files: loading, validation and mission matching."""
import textwrap

import pytest
import yaml

from plugins.pipeline_demo.story import (
    Condition,
    StoryError,
    load_stories,
    load_story,
    mission_matches,
    reload_stories,
)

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


@pytest.fixture(autouse=True)
def _fresh_cache():
    reload_stories()
    yield
    reload_stories()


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
        (VALID.replace("briefing: Score it.", "briefing: Score it.\n        local_only: true"),
         "no main mission available on the hosted demo"),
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


def mutated(fn):
    """VALID as a dict, changed by ``fn``, dumped back to YAML text."""
    d = yaml.safe_load(VALID)
    fn(d)
    return yaml.safe_dump(d)


def _mission(d, act=0, idx=0):
    return d["acts"][act]["missions"][idx]


def _where(d):
    return _mission(d, 1)["complete_when"]["where"]


def _set(target, key, value):
    def fn(d):
        target(d)[key] = value
    return fn


TYPE_CASES = [
    ("- a\n- b\n", "top level must be a mapping"),
    (mutated(lambda d: d.update(acts="x")), "'acts' must be a non-empty list"),
    (mutated(lambda d: d.update(acts=[])), "'acts' must be a non-empty list"),
    (mutated(lambda d: d["acts"].__setitem__(0, "x")), "act #1 must be a mapping"),
    (mutated(lambda d: d["acts"][0].update(missions=[])), "'missions' must be a non-empty list"),
    (mutated(lambda d: d["acts"][0].update(missions="x")), "'missions' must be a non-empty list"),
    (mutated(lambda d: d["acts"][0]["missions"].__setitem__(0, 5)), "mission #1 must be a mapping"),
    (mutated(_set(lambda d: _mission(d), "complete_when", "x")), "'complete_when' must be a mapping"),
    (mutated(_set(lambda d: _mission(d, 1)["complete_when"], "where", [1])), "'where' must be a mapping"),
    (mutated(lambda d: d.update(slug=5)), "'slug' must be a non-empty string"),
    (mutated(lambda d: d.update(title=["a"])), "'title' must be a non-empty string"),
    (mutated(lambda d: d.update(dataset=3)), "'dataset' must be a non-empty string"),
    (mutated(lambda d: d.update(premise=True)), "'premise' must be a non-empty string"),
    (mutated(lambda d: d.update(title="")), "'title' must be a non-empty string"),
    (mutated(_set(lambda d: d["acts"][0], "pillar", 5)), "'pillar' must be a non-empty string"),
    (mutated(_set(lambda d: d["acts"][0], "slug", 7)), "'slug' must be a non-empty string"),
    (mutated(_set(lambda d: _mission(d), "slug", 5)), "'slug' must be a non-empty string"),
    (mutated(_set(lambda d: _mission(d), "kind", 1)), "'kind' must be a non-empty string"),
    (mutated(_set(lambda d: _mission(d), "briefing", 7)), "'briefing' must be a non-empty string"),
    (mutated(_set(lambda d: _mission(d)["complete_when"], "event", 9)), "'event' must be a non-empty string"),
    (mutated(_set(lambda d: _mission(d), "hints", "abc")), "'hints' must be a list of strings"),
    (mutated(_set(lambda d: _mission(d), "hints", [1])), "'hints' must be a list of strings"),
    (mutated(_set(lambda d: _mission(d), "local_only", "no")), "'local_only' must be true or false"),
    (mutated(_set(lambda d: _mission(d), "local_only", 1)), "'local_only' must be true or false"),
    (mutated(_set(lambda d: _mission(d), "minutes", 0)), "'minutes' must be a positive finite number"),
    (mutated(_set(lambda d: _mission(d), "minutes", -1)), "'minutes' must be a positive finite number"),
    (mutated(_set(lambda d: _mission(d), "minutes", float("nan"))), "'minutes' must be a positive finite number"),
    (mutated(_set(lambda d: _mission(d), "minutes", float("inf"))), "'minutes' must be a positive finite number"),
    (mutated(_set(lambda d: _mission(d), "minutes", "soon")), "'minutes' must be a positive finite number"),
    (mutated(_set(lambda d: _mission(d), "minutes", True)), "'minutes' must be a positive finite number"),
    (mutated(_set(_where, "score", {"in": 5})), "'in' needs a list"),
    (mutated(_set(_where, "score", {"gte": "high"})), "'gte' needs a finite number"),
    (mutated(_set(_where, "score", {"lt": True})), "'lt' needs a finite number"),
    (mutated(_set(_where, "score", {"in": [[1], [2]]})), "'in' elements must be single values"),
    (mutated(_set(_where, "score", {"in": [{"a": 1}]})), "'in' elements must be single values"),
    (mutated(_set(_where, "score", {"gte": float("nan")})), "'gte' needs a finite number"),
    (mutated(_set(_where, "score", {"lt": float("inf")})), "'lt' needs a finite number"),
    (mutated(_set(_where, "score", {"gt": float("-inf")})), "'gt' needs a finite number"),
    (mutated(_set(_where, "score", {"lte": 10**400})), "'lte' needs a finite number"),
    (mutated(_set(lambda d: _mission(d), "minutes", 10**400)), "'minutes' must be a positive finite number"),
    (mutated(_set(_where, "score", {"truthy": "yes"})), "'truthy' needs true or false"),
    (mutated(_set(_where, "score", {"eq": [1]})), "'eq' needs a single value"),
    (mutated(_set(_where, "score", {"ne": {"a": 1}})), "'ne' needs a single value"),
    (mutated(_set(_where, "score", "high")), "must be one operator"),
    (mutated(_set(_where, "score", {"gte": 1, "lte": 2})), "must be one operator"),
    (mutated(_set(_where, 5, {"gte": 1})), "field names must be strings"),
    (mutated(lambda d: d["acts"][1].update(slug="intake")), "duplicate act slug"),
]


@pytest.mark.parametrize("text, message", TYPE_CASES)
def test_malformed_values_raise_story_error(tmp_path, text, message):
    with pytest.raises(StoryError, match=message):
        load_story(write(tmp_path, text))


def test_error_names_file_act_and_mission(tmp_path):
    text = mutated(_set(lambda d: _mission(d, 1), "kind", "bonus"))
    with pytest.raises(StoryError, match=r"s\.yaml: act 'fair': mission 'score'"):
        load_story(write(tmp_path, text))


def test_invalid_yaml_syntax(tmp_path):
    with pytest.raises(StoryError, match="not valid YAML"):
        load_story(write(tmp_path, "slug: [unclosed\n"))


def test_unreadable_files(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_bytes(b"slug: \xff\xfe\x00")
    with pytest.raises(StoryError, match="cannot read"):
        load_story(bad)
    with pytest.raises(StoryError, match="cannot read"):
        load_story(tmp_path / "nope.yaml")


def test_story_is_hashable(tmp_path):
    story = load_story(write(tmp_path, VALID))
    assert isinstance(hash(story), int)


def test_story_with_mixed_in_list_is_hashable(tmp_path):
    text = mutated(_set(_where, "score", {"in": ["a", 1, None]}))
    assert isinstance(hash(load_story(write(tmp_path, text))), int)


@pytest.mark.parametrize(
    "op, value, actual, expected",
    [
        ("eq", "a", "a", True), ("eq", "a", "b", False), ("eq", None, None, True),
        ("ne", "a", "b", True), ("ne", "a", "a", False),
        ("gt", 5, 6, True), ("gt", 5, 5, False),
        ("gte", 5, 5, True), ("gte", 5, 4.9, False),
        ("lt", 5, 4, True), ("lt", 5, 5, False),
        ("lte", 5, 5, True), ("lte", 5, 5.1, False),
        ("in", ("a", "b"), "b", True), ("in", ("a", "b"), "c", False),
        ("truthy", True, 1, True), ("truthy", True, 0, False),
        ("truthy", False, 0, True), ("truthy", False, "x", False),
        # ordering operators ignore booleans and non-numbers
        ("gte", 1, True, False), ("lte", 1, True, False), ("gt", 0, True, False),
        ("lt", 5, False, False), ("gte", 1, "9", False), ("gt", 1, None, False),
    ],
)
def test_condition_operators(op, value, actual, expected):
    assert Condition("x", op, value).holds({"x": actual}) is expected


@pytest.mark.parametrize(
    "op, value",
    [("eq", 1), ("ne", 1), ("gt", 1), ("gte", 1), ("lt", 1), ("lte", 1),
     ("in", (1,)), ("truthy", True), ("truthy", False)],
)
def test_missing_field_never_matches(op, value):
    assert Condition("x", op, value).holds({}) is False


def test_unknown_slugs_raise_key_error(tmp_path):
    story = load_story(write(tmp_path, VALID))
    with pytest.raises(KeyError):
        story.mission("nope")
    with pytest.raises(KeyError):
        story.act_of("nope")


def test_duplicate_story_slug_across_files(tmp_path):
    write(tmp_path, VALID, "a.yaml")
    write(tmp_path, VALID, "b.yaml")
    with pytest.raises(StoryError, match=r"duplicate story slug 'test'.*a\.yaml.*b\.yaml"):
        load_stories(tmp_path)


def test_missing_directory(tmp_path):
    with pytest.raises(StoryError, match="not a directory"):
        load_stories(tmp_path / "absent")


def test_only_yaml_files_are_read(tmp_path):
    write(tmp_path, VALID, "a.yaml")
    write(tmp_path, "not: a story", "notes.txt")
    assert list(load_stories(tmp_path)) == ["test"]


def test_reload_stories_picks_up_edits(tmp_path):
    path = write(tmp_path, VALID, "a.yaml")
    assert load_stories(tmp_path)["test"].title == "Test story"
    path.write_text(VALID.replace("Test story", "Edited"))
    assert load_stories(tmp_path)["test"].title == "Test story"  # cached
    reload_stories()
    assert load_stories(tmp_path)["test"].title == "Edited"


def test_loaded_mapping_is_read_only(tmp_path):
    write(tmp_path, VALID, "a.yaml")
    stories = load_stories(tmp_path)
    with pytest.raises(TypeError):
        stories["other"] = None
