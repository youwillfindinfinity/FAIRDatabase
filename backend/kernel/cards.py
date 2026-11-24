"""Cards that plugins add to the dashboard home.

A plugin registers a template and a condition. ``dashboard/dashboard.html`` includes every
registered template whose condition is true, in a full-width row above the built-in cards. With
nothing registered, the page renders exactly as before. A card template is a normal Jinja
template that is included in the page's context.
"""
from __future__ import annotations

import logging
from typing import Callable

__all__ = ["register", "active", "clear"]

_log = logging.getLogger(__name__)
_cards: dict[str, Callable[[], bool]] = {}


def register(template: str, when: Callable[[], bool]) -> None:
    """Show ``template`` on the dashboard home where ``when()`` is true."""
    _cards[template] = when


def active() -> list[str]:
    shown = []
    for template, when in list(_cards.items()):
        try:
            if when():
                shown.append(template)
        except Exception:  # noqa: BLE001 — a broken condition hides its card only
            _log.exception("dashboard card condition for %s failed", template)
    return shown


def clear() -> None:
    _cards.clear()
