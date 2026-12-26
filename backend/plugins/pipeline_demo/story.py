"""Story files (design section 4.1): acts, missions, and what completes them.

A story is a YAML file in ``stories/``. Each mission names the trace event that
completes it and optional conditions on that event's technical values, e.g.
``complete_when: {event: fair.score_computed, where: {score: {gte: 80}}}``.

A world file may split into tracks (design section 4.4): instead of ``acts`` it lists
``tracks: [name, ...]``, and each track is ``<world>/<name>.yaml`` with ``track``, ``title``,
``setup``, ``starts_from``, ``available``, an optional ``minutes`` and its one ``act``. The world
file then loads as the run-through (all acts in track order) and every track as a story of its
own, ``<world>-<track>``.

Every malformed file raises :class:`StoryError` naming the file, act and mission.

Matching rules: a condition on a field the event does not carry never matches,
whatever the operator (so ``truthy: false`` and ``ne`` do not match a missing
field either). Ordering operators (gt, gte, lt, lte) only match real numbers;
booleans and strings never match them.
"""
from __future__ import annotations

import math
import re
import types
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from kernel.trace import PILLARS

__all__ = [
    "STORIES_DIR",
    "StoryError",
    "Condition",
    "GuideStep",
    "Mission",
    "Act",
    "Story",
    "load_story",
    "load_stories",
    "reload_stories",
    "mission_matches",
]

STORIES_DIR = Path(__file__).resolve().parent / "stories"
KINDS = ("main", "side")
STARTS_FROM = ("none", "loaded", "standardised")
_TRACK_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_ORDERING = ("gt", "gte", "lt", "lte")
_OPS = {
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
    "in": lambda a, b: a in b,
    "truthy": lambda a, b: bool(a) is bool(b),
}


class StoryError(ValueError):
    pass


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_finite(x) -> bool:
    try:
        return _is_number(x) and math.isfinite(x)
    except OverflowError:  # an int too large for a float
        return False


def _is_scalar(x) -> bool:
    return x is None or isinstance(x, (str, int, float, bool))


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: object

    def holds(self, technical: dict) -> bool:
        if self.field not in technical:
            return False
        actual = technical[self.field]
        if self.op in _ORDERING and not _is_number(actual):
            return False
        try:
            return _OPS[self.op](actual, self.value)
        except TypeError:
            return False


GUIDE_ACTIONS = ("click", "type", "choose", "look")
MAX_GUIDE_STEPS = 8
_PAGE_RE = re.compile(r"/[A-Za-z0-9_/.-]*")
_TARGET_RE = re.compile(r"^(#[A-Za-z][A-Za-z0-9_-]*|guide:[a-z0-9][a-z0-9-]*)$")


@dataclass(frozen=True)
class GuideStep:
    """One "Show me" arrow: where to look on which page, and what to say (design: Task 9c)."""

    page: str
    target: str
    say: str
    action: str = "click"
    value: str | None = None

    @property
    def selector(self) -> str:
        if self.target.startswith("guide:"):
            return f'[data-guide="{self.target[6:]}"]'
        return self.target


@dataclass(frozen=True)
class Mission:
    slug: str
    title: str
    pillar: str
    kind: str
    minutes: float
    briefing: str
    hints: tuple
    event: str
    conditions: tuple
    local_only: bool = False
    guide: tuple = ()


@dataclass(frozen=True)
class Act:
    slug: str
    title: str
    pillar: str
    missions: tuple


@dataclass(frozen=True)
class Story:
    slug: str
    title: str
    premise: str
    dataset: str
    acts: tuple
    world: str = ""                 # the world's slug (the story's own slug when it has no tracks)
    world_title: str = ""
    track: str | None = None        # None for a run-through
    setup: str = ""
    starts_from: str = "none"       # what the server prepares when the story starts: see STARTS_FROM
    available: bool = True
    minutes: float | None = None    # overrides the sum of the main missions' minutes
    tracks: tuple = ()              # of a run-through: the track stories' slugs, in order

    def main_minutes(self, mode) -> float:
        if self.minutes is not None:
            return self.minutes
        return round(sum(m.minutes for m in self.missions()
                         if m.kind == "main" and (mode == "local" or not m.local_only)), 1)

    def missions(self):
        return [m for act in self.acts for m in act.missions]

    def mission(self, slug):
        for m in self.missions():
            if m.slug == slug:
                return m
        raise KeyError(slug)

    def act_of(self, mission_slug):
        for act in self.acts:
            if any(m.slug == mission_slug for m in act.missions):
                return act
        raise KeyError(mission_slug)


def _string(d, key, where):
    if key not in d or d[key] is None:
        raise StoryError(f"{where}: missing {key!r}")
    v = d[key]
    if not isinstance(v, str) or not v.strip():
        raise StoryError(f"{where}: {key!r} must be a non-empty string, not {v!r}")
    return v


def _mapping(v, what, where):
    if not isinstance(v, dict):
        raise StoryError(f"{where}: {what} must be a mapping")
    return v


def _items(d, key, where):
    if key not in d or d[key] is None:
        raise StoryError(f"{where}: missing {key!r}")
    v = d[key]
    if not isinstance(v, list) or not v:
        raise StoryError(f"{where}: {key!r} must be a non-empty list")
    return v


def _hints(d, where):
    v = d.get("hints", [])
    if not isinstance(v, list) or not all(isinstance(h, str) for h in v):
        raise StoryError(f"{where}: 'hints' must be a list of strings")
    return tuple(v)


def _flag(d, key, where):
    v = d.get(key, False)
    if not isinstance(v, bool):
        raise StoryError(f"{where}: {key!r} must be true or false, not {v!r}")
    return v


def _minutes(d, where):
    v = d.get("minutes", 1)
    if not _is_finite(v) or v <= 0:
        raise StoryError(f"{where}: 'minutes' must be a positive finite number, not {v!r}")
    return float(v)


def _check_value(op, value, fld, where):
    if op == "in":
        if not isinstance(value, list):
            raise StoryError(f"{where}: operator 'in' needs a list on {fld!r}")
        if not all(_is_scalar(x) for x in value):
            raise StoryError(f"{where}: 'in' elements must be single values on {fld!r}")
        return tuple(value)
    if op in _ORDERING:
        if not _is_finite(value):
            raise StoryError(f"{where}: operator {op!r} needs a finite number on {fld!r}, not {value!r}")
    elif op == "truthy":
        if not isinstance(value, bool):
            raise StoryError(f"{where}: operator 'truthy' needs true or false on {fld!r}")
    elif not _is_scalar(value):
        raise StoryError(f"{where}: operator {op!r} needs a single value on {fld!r}")
    return value


def _conditions(where_spec, where):
    out = []
    for fld, spec in (where_spec or {}).items():
        if not isinstance(fld, str):
            raise StoryError(f"{where}: condition field names must be strings, not {fld!r}")
        if not isinstance(spec, dict) or len(spec) != 1:
            raise StoryError(f"{where}: condition on {fld!r} must be one operator")
        (op, value), = spec.items()
        if op not in _OPS:
            raise StoryError(f"{where}: unknown operator {op!r} on {fld!r}")
        out.append(Condition(fld, op, _check_value(op, value, fld, where)))
    return tuple(out)


def _guide(m, mw):
    raw = m.get("guide")
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise StoryError(f"{mw}: 'guide' must be a list")
    if len(raw) > MAX_GUIDE_STEPS:
        raise StoryError(f"{mw}: 'guide' has {len(raw)} steps, at most {MAX_GUIDE_STEPS} are allowed")
    steps = []
    for i, g in enumerate(raw, 1):
        sw = f"{mw}: guide step {i}"
        if not isinstance(g, dict):
            raise StoryError(f"{sw}: must be a mapping")
        page = _string(g, "page", sw)
        if not _PAGE_RE.fullmatch(page) or page.startswith("//"):
            raise StoryError(f"{sw}: 'page' must be a path starting with '/', not {page!r}")
        target = _string(g, "target", sw)
        if not _TARGET_RE.match(target):
            raise StoryError(f"{sw}: 'target' must be '#id' or 'guide:name', not {target!r}")
        say = _string(g, "say", sw)
        if len(say) > 140:
            raise StoryError(f"{sw}: 'say' is {len(say)} characters, at most 140 are allowed")
        action = g.get("action", "click")
        if action not in GUIDE_ACTIONS:
            raise StoryError(f"{sw}: 'action' must be one of {GUIDE_ACTIONS}, not {action!r}")
        value = g.get("value")
        if value is not None:
            if action not in ("type", "choose"):
                raise StoryError(f"{sw}: 'value' is only allowed with action 'type' or 'choose'")
            if not isinstance(value, str) or not value or len(value) > 80:
                raise StoryError(f"{sw}: 'value' must be a string of 1 to 80 characters")
        steps.append(GuideStep(page, target, say, action, value))
    return tuple(steps)


def _mission(m, aw, pillar):
    mw = f"{aw}: mission {m.get('slug', '?')!r}"
    slug = _string(m, "slug", mw)
    kind = _string(m, "kind", mw)
    if kind not in KINDS:
        raise StoryError(f"{mw}: kind must be one of {KINDS}, not {kind!r}")
    done = _mapping(_need_present(m, "complete_when", mw), "'complete_when'", mw)
    where_spec = done.get("where")
    if where_spec is not None:
        _mapping(where_spec, "'where'", mw)
    return Mission(
        slug=slug,
        title=_string(m, "title", mw),
        pillar=pillar,
        kind=kind,
        minutes=_minutes(m, mw),
        briefing=_string(m, "briefing", mw).strip(),
        hints=_hints(m, mw),
        event=_string(done, "event", mw),
        conditions=_conditions(where_spec, mw),
        local_only=_flag(m, "local_only", mw),
        guide=_guide(m, mw),
    )


def _need_present(d, key, where):
    if key not in d or d[key] is None:
        raise StoryError(f"{where}: missing {key!r}")
    return d[key]


def _read(path: Path, where: str) -> dict:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise StoryError(f"{where}: not valid YAML: {exc}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise StoryError(f"{where}: cannot read the file: {exc}") from exc
    return _mapping(raw, "top level", where)


def _act(a, where, seen, act_slugs) -> Act:
    """One act; ``seen`` and ``act_slugs`` collect the slugs used so far, across a world's files."""
    aw = f"{where}: act {a.get('slug', '?')!r}"
    slug = _string(a, "slug", aw)
    if slug in act_slugs:
        raise StoryError(f"{aw}: duplicate act slug {slug!r}")
    act_slugs.add(slug)
    pillar = _string(a, "pillar", aw)
    if pillar not in PILLARS:
        raise StoryError(f"{aw}: unknown pillar {pillar!r}")
    missions = []
    for j, m in enumerate(_items(a, "missions", aw), 1):
        if not isinstance(m, dict):
            raise StoryError(f"{aw}: mission #{j} must be a mapping")
        mission = _mission(m, aw, pillar)
        if mission.slug in seen:
            raise StoryError(f"{where}: duplicate mission slug {mission.slug!r}")
        seen.add(mission.slug)
        missions.append(mission)
    if not any(m.kind == "main" for m in missions):
        raise StoryError(f"{aw}: has no main mission")
    if not any(m.kind == "main" and not m.local_only for m in missions):
        raise StoryError(
            f"{aw}: has no main mission available on the hosted demo "
            "(all its main missions are local_only)"
        )
    return Act(slug, _string(a, "title", aw), pillar, tuple(missions))


def _track(path: Path, name: str, world: dict, seen, act_slugs) -> Story:
    where = f"{path.parent.name}/{path.name}"
    raw = _read(path, where)
    if _string(raw, "track", where) != name:
        raise StoryError(f"{where}: 'track' must be {name!r}, not {raw['track']!r}")
    starts_from = _string(raw, "starts_from", where)
    if starts_from not in STARTS_FROM:
        raise StoryError(f"{where}: 'starts_from' must be one of {STARTS_FROM}, not {starts_from!r}")
    available = raw.get("available", True)
    if not isinstance(available, bool):
        raise StoryError(f"{where}: 'available' must be true or false, not {available!r}")
    act = _act(_mapping(_need_present(raw, "act", where), "'act'", where), where, seen, act_slugs)
    return Story(
        slug=f"{world['slug']}-{name}",
        title=_string(raw, "title", where),
        premise=world["premise"],
        dataset=world["dataset"],
        acts=(act,),
        world=world["slug"],
        world_title=world["title"],
        track=name,
        setup=_string(raw, "setup", where).strip(),
        starts_from=starts_from,
        available=available,
        minutes=_minutes(raw, where) if "minutes" in raw else None,
    )


def _load_world(path: Path):
    """``(story, track stories)`` of one top-level file; a file with ``acts`` has no tracks."""
    where = path.name
    raw = _read(path, where)
    world = {k: _string(raw, k, where) for k in ("slug", "title", "premise", "dataset")}
    world["premise"] = world["premise"].strip()
    seen, act_slugs = set(), set()
    if "tracks" not in raw:
        acts = []
        for i, a in enumerate(_items(raw, "acts", where), 1):
            if not isinstance(a, dict):
                raise StoryError(f"{where}: act #{i} must be a mapping")
            acts.append(_act(a, where, seen, act_slugs))
        return Story(**world, acts=tuple(acts), world=world["slug"], world_title=world["title"]), ()
    if "acts" in raw:
        raise StoryError(f"{where}: give 'tracks' or 'acts', not both")
    names = _items(raw, "tracks", where)
    folder = path.with_suffix("")
    for name in names:
        if not isinstance(name, str) or not _TRACK_RE.fullmatch(name):
            raise StoryError(f"{where}: bad track name {name!r}")
        if names.count(name) > 1:
            raise StoryError(f"{where}: track {name!r} is listed twice")
        if not (folder / f"{name}.yaml").is_file():
            raise StoryError(f"{where}: unknown track {name!r} (no file {folder.name}/{name}.yaml)")
    for extra in sorted(folder.glob("*.yaml")):
        if extra.stem not in names:
            raise StoryError(f"{folder.name}/{extra.name}: unknown track, {where} does not list it")
    tracks = tuple(_track(folder / f"{name}.yaml", name, world, seen, act_slugs) for name in names)
    run = Story(**world, acts=tuple(a for t in tracks for a in t.acts), world=world["slug"],
                world_title=world["title"], tracks=tuple(t.slug for t in tracks))
    return run, tracks


def load_story(path) -> Story:
    """The story of one top-level file (the run-through, when the file lists tracks)."""
    return _load_world(Path(path))[0]


@lru_cache(maxsize=8)
def _load_dir(directory: str):
    root = Path(directory)
    if not root.is_dir():
        raise StoryError(f"{directory}: not a directory")
    stories, origin = {}, {}
    for p in sorted(root.glob("*.yaml")):
        run, tracks = _load_world(p)
        for story in (run, *tracks):
            if story.slug in stories:
                raise StoryError(
                    f"duplicate story slug {story.slug!r} in {origin[story.slug]} and {p.name}"
                )
            stories[story.slug] = story
            origin[story.slug] = p.name
    return types.MappingProxyType(stories)


def load_stories(directory=None):
    """Read-only mapping of slug to story for the ``*.yaml`` files in ``directory`` and their tracks.

    Defaults to the plugin's ``stories/``. Other extensions are ignored. The result
    is cached; call :func:`reload_stories` after editing a file.
    """
    return _load_dir(str(Path(directory or STORIES_DIR).resolve()))


def reload_stories() -> None:
    """Forget cached stories (development and tests)."""
    _load_dir.cache_clear()


def mission_matches(mission: Mission, event: str, technical: dict) -> bool:
    return event == mission.event and all(c.holds(technical) for c in mission.conditions)
