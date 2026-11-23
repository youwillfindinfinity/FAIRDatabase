"""Story files (design section 4.1): acts, missions, and what completes them.

A story is a YAML file in ``stories/``. Each mission names the trace event that
completes it and optional conditions on that event's technical values, e.g.
``complete_when: {event: fair.score_computed, where: {score: {gte: 80}}}``.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from kernel.trace import PILLARS

__all__ = [
    "STORIES_DIR",
    "StoryError",
    "Condition",
    "Mission",
    "Act",
    "Story",
    "load_story",
    "load_stories",
    "mission_matches",
]

STORIES_DIR = Path(__file__).resolve().parent / "stories"
KINDS = ("main", "side")
_OPS = {
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
    "gt": lambda a, b: a is not None and a > b,
    "gte": lambda a, b: a is not None and a >= b,
    "lt": lambda a, b: a is not None and a < b,
    "lte": lambda a, b: a is not None and a <= b,
    "in": lambda a, b: a in b,
    "truthy": lambda a, b: bool(a) is bool(b),
}


class StoryError(ValueError):
    pass


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: object

    def holds(self, technical: dict) -> bool:
        if self.field not in technical:
            return False
        try:
            return _OPS[self.op](technical[self.field], self.value)
        except TypeError:
            return False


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


def _need(d, key, where):
    if key not in d or d[key] in (None, ""):
        raise StoryError(f"{where}: missing {key!r}")
    return d[key]


def _conditions(where_spec, where):
    out = []
    for fld, spec in (where_spec or {}).items():
        if not isinstance(spec, dict) or len(spec) != 1:
            raise StoryError(f"{where}: condition on {fld!r} must be one operator")
        (op, value), = spec.items()
        if op not in _OPS:
            raise StoryError(f"{where}: unknown operator {op!r} on {fld!r}")
        out.append(Condition(str(fld), op, value))
    return tuple(out)


def load_story(path) -> Story:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise StoryError(f"{path.name}: not valid YAML: {exc}") from exc
    where = path.name
    acts, seen = [], set()
    for a in _need(raw, "acts", where):
        aw = f"{where}: act {a.get('slug', '?')!r}"
        pillar = _need(a, "pillar", aw)
        if pillar not in PILLARS:
            raise StoryError(f"{aw}: unknown pillar {pillar!r}")
        missions = []
        for m in _need(a, "missions", aw):
            mw = f"{aw}: mission {m.get('slug', '?')!r}"
            slug = _need(m, "slug", mw)
            if slug in seen:
                raise StoryError(f"{where}: duplicate mission slug {slug!r}")
            seen.add(slug)
            kind = _need(m, "kind", mw)
            if kind not in KINDS:
                raise StoryError(f"{mw}: kind must be one of {KINDS}, not {kind!r}")
            done = _need(m, "complete_when", mw)
            missions.append(
                Mission(
                    slug=slug,
                    title=_need(m, "title", mw),
                    pillar=pillar,
                    kind=kind,
                    minutes=float(m.get("minutes", 1)),
                    briefing=str(_need(m, "briefing", mw)).strip(),
                    hints=tuple(str(h) for h in m.get("hints", [])),
                    event=_need(done, "event", mw),
                    conditions=_conditions(done.get("where"), mw),
                    local_only=bool(m.get("local_only", False)),
                )
            )
        if not any(m.kind == "main" for m in missions):
            raise StoryError(f"{aw}: has no main mission")
        acts.append(Act(_need(a, "slug", aw), _need(a, "title", aw), pillar, tuple(missions)))
    return Story(
        slug=_need(raw, "slug", where),
        title=_need(raw, "title", where),
        premise=str(_need(raw, "premise", where)).strip(),
        dataset=_need(raw, "dataset", where),
        acts=tuple(acts),
    )


@lru_cache(maxsize=8)
def _load_dir(directory: str) -> dict:
    return {s.slug: s for s in (load_story(p) for p in sorted(Path(directory).glob("*.yaml")))}


def load_stories(directory=None) -> dict:
    """All stories in ``directory`` (default: the plugin's ``stories/``), by slug."""
    return _load_dir(str(directory or STORIES_DIR))


def mission_matches(mission: Mission, event: str, technical: dict) -> bool:
    return event == mission.event and all(c.holds(technical) for c in mission.conditions)
