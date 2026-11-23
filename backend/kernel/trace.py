"""Behind-the-scenes events. See the pipeline demo design, section 3.

A feature calls ``emit`` to report what it just did: once as a plain sentence
for a researcher and once with the technical values. Listeners (the pipeline
demo plugin) decide what to do with an event. With no listener registered,
``emit`` does nothing, so the core never depends on who is listening.

``data_fields`` names the keys of ``technical`` that can hold data values (an
example row, a hash before/after). ``TraceEvent.without_data()`` drops them,
for anything that must never see data, such as the chat guide.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from flask import g, has_request_context

__all__ = [
    "PILLARS",
    "TraceEvent",
    "add_listener",
    "remove_listener",
    "clear_listeners",
    "emit",
]

PILLARS = ("intake", "standardisation", "fair", "gdpr", "fl", "finale")

_log = logging.getLogger(__name__)
_listeners: list[Callable[["TraceEvent"], None]] = []


@dataclass(frozen=True)
class TraceEvent:
    event: str
    plain: str
    technical: dict = field(default_factory=dict)
    data_fields: tuple = ()
    pillar: str | None = None
    user: str | None = None
    ts: float = 0.0

    def without_data(self) -> dict:
        """The technical values with every data-carrying field removed."""
        return {k: v for k, v in self.technical.items() if k not in self.data_fields}


def add_listener(fn: Callable[[TraceEvent], None]) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def remove_listener(fn: Callable[[TraceEvent], None]) -> None:
    if fn in _listeners:
        _listeners.remove(fn)


def clear_listeners() -> None:
    _listeners.clear()


def emit(event, *, plain, technical=None, data_fields=(), pillar=None):
    """Report what just happened. Returns the event, or None with no listeners."""
    if not _listeners:
        return None
    if pillar is not None and pillar not in PILLARS:
        raise ValueError(f"unknown pillar {pillar!r}; expected one of {PILLARS}")
    user = getattr(g, "user", None) if has_request_context() else None
    ev = TraceEvent(
        event=event,
        plain=plain,
        technical=dict(technical or {}),
        data_fields=tuple(data_fields),
        pillar=pillar,
        user=str(user) if user is not None else None,
        ts=time.time(),
    )
    for fn in list(_listeners):
        try:
            fn(ev)
        except Exception:  # noqa: BLE001 — a listener must never break the feature
            _log.exception("trace listener %r failed", fn)
    return ev
