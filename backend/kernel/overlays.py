"""Page overlays that plugins add on top of the core layout.

A plugin registers a template and a condition. ``dashboard/layout.html``
includes every registered template whose condition is true for the current
request. With nothing registered, pages render exactly as before.

Overlays are included before the page's own scripts (jQuery, Bootstrap, …), so an
overlay must be self-contained: its markup plus plain JavaScript that does not
depend on those libraries.
"""
from __future__ import annotations

import logging
from typing import Callable

__all__ = ["register", "active", "clear"]

_log = logging.getLogger(__name__)
_overlays: dict[str, Callable[[], bool]] = {}


def register(template: str, when: Callable[[], bool]) -> None:
    """Show ``template`` on every layout page where ``when()`` is true."""
    _overlays[template] = when


def active() -> list[str]:
    """Templates to include on the current page."""
    shown = []
    for template, when in list(_overlays.items()):
        try:
            if when():
                shown.append(template)
        except Exception:  # noqa: BLE001 — a broken condition hides its overlay only
            _log.exception("overlay condition for %s failed", template)
    return shown


def clear() -> None:
    _overlays.clear()
