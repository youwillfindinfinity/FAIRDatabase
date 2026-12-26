"""Board state (design section 4.3): which acts are open, what to do next."""
from __future__ import annotations

from dataclasses import dataclass

from .story import Story, mission_matches

__all__ = ["BoardState", "board_state", "newly_completed"]


@dataclass(frozen=True)
class BoardState:
    completed: frozenset
    unlocked_acts: tuple
    current_mission: str | None
    missions_done: int
    missions_total: int
    badges: int
    minutes_left_main: float


def _eligible(mission, mode):
    return not mission.local_only or mode == "local"


def _unlocked(story: Story, completed, mode):
    unlocked = []
    for act in story.acts:
        unlocked.append(act.slug)
        mains = [m for m in act.missions if m.kind == "main" and _eligible(m, mode)]
        if not all(m.slug in completed for m in mains):
            break
    return tuple(unlocked)


def board_state(story: Story, completed, mode) -> BoardState:
    known = {m.slug for m in story.missions()}
    completed = frozenset(completed) & known
    unlocked = _unlocked(story, completed, mode)
    eligible = [m for m in story.missions() if _eligible(m, mode)]
    current = None
    for act in story.acts:
        if act.slug not in unlocked:
            break
        for m in act.missions:
            if m.kind == "main" and _eligible(m, mode) and m.slug not in completed:
                current = m.slug
                break
        if current is not None:
            break
    return BoardState(
        completed=completed,
        unlocked_acts=unlocked,
        current_mission=current,
        missions_done=sum(m.slug in completed for m in eligible),
        missions_total=len(eligible),
        badges=sum(m.kind == "side" and m.slug in completed for m in eligible),
        minutes_left_main=round(sum(m.minutes for m in eligible
                                    if m.kind == "main" and m.slug not in completed), 1),
    )


def newly_completed(story: Story, completed, event, technical, mode) -> list:
    """Missions this event completes: open act, eligible, not yet done, conditions met.

    An event marked ``prepared`` reports work the platform did for the user and completes nothing.
    """
    if technical.get("prepared") is True:
        return []
    completed = frozenset(completed)
    unlocked = _unlocked(story, completed, mode)
    return [
        m.slug
        for act in story.acts if act.slug in unlocked
        for m in act.missions
        if _eligible(m, mode) and m.slug not in completed
        and mission_matches(m, event, technical)
    ]
