"""Optional usage recording for a study of the demo.

The recording is made and kept in the participant's own browser. The server sees nothing until the participant has looked
at the file and pressed "Share"; it then writes one CSV to ``FAIRDB_STUDY_DIR``. That CSV holds no account, session,
address, name or clock time, and only names from fixed lists (pages of this app, actions, labels of our own controls): typed
text, data values, column names and ids are refused here as well as not recorded there.

People may use their own data while recording, so this must hold whatever they load: a label counts only when it stands
in our own templates (``known_items``), and no template builds one from data (a test checks that).

Off unless ``FAIRDB_STUDY_VERSION`` or ``FAIRDB_STUDY_DIR`` is set. The version is that of the information letter and
consent text; it is written into every file. Without a folder (a researcher's own computer) the file can only be
downloaded.
"""
from __future__ import annotations

import csv
import io
import os
import random
import re
import secrets
import time
from collections import Counter
from datetime import date
from pathlib import Path

from flask import current_app, has_request_context, request, session

from kernel.env import get as env_get

from .story import load_stories

__all__ = ["COLUMNS", "ACTIONS", "StudyError", "enabled", "version", "folder", "token", "page_label", "recorder_visible", "check",
           "to_csv", "save", "collect", "summarise", "can_share", "known_items"]

COLUMNS = ("second", "page", "action", "item", "mission", "value")
INFO = ("recording", "consent_version", "demo_version", "people", "publish")
PEOPLE = ("1", "2", "3+")
STOPS = ("done", "time_up", "stuck", "lost_interest", "other", "not_said")
FIELD_KINDS = ("text", "choice", "checkbox", "slider", "file")
# action -> what its value may be (a pattern); every other value is refused
ACTIONS = {
    "start": r"",
    "page": r"arrows (on|off|unknown)",
    "click": r"(button|link|other)",
    "change": "(" + "|".join(FIELD_KINDS) + ")",
    "hint": r"[1-9]",
    "message": r"",
    "error": r"[45][0-9][0-9]",
    "track": r"[a-z][a-z-]{0,40}",
    "mission_done": r"[a-z][a-z0-9-]{0,40}",
    "hidden": r"",
    "visible": r"",
    "stop": "(" + "|".join(STOPS) + ")",
}
MAX_ROWS = 6000
MAX_SECONDS = 24 * 3600
MAX_BYTES = 1_000_000
_CODE = re.compile(r"[A-HJ-NP-Z2-9]{8}")
_ITEM = re.compile(r"([a-z]+(-[a-z]+){0,6})?")            # a data-guide label or one of our own button ids: no digits
_MISSION = re.compile(r"([a-z][a-z0-9-]{0,40})?")
_VERSION = re.compile(r"[A-Za-z0-9._ -]{1,40}")


class StudyError(ValueError):
    """A recording that cannot be accepted; the message is shown to the participant."""


def folder():
    """Where shared recordings are written, or None when the study is off."""
    raw = (env_get("FAIRDB_STUDY_DIR") or "").strip()
    return Path(raw) if raw else None


def can_share() -> bool:
    return folder() is not None


def enabled() -> bool:
    return can_share() or bool((env_get("FAIRDB_STUDY_VERSION") or "").strip())


def known_items() -> frozenset:
    """Every label that stands in our own templates, plus the track cards (named after our own story files)."""
    app = current_app._get_current_object()
    if "pd_study_items" not in app.extensions:
        found = set()
        for name in app.jinja_env.list_templates(filter_func=lambda n: n.endswith(".html")):
            source = app.jinja_env.loader.get_source(app.jinja_env, name)[0]
            found.update(re.findall(r'data-guide="([a-z-]+)"', source), re.findall(r'id="((?:pd|ft)-[a-z-]+)"', source))
        found.update(f"pd-{part}-{slug}" for part in ("world", "track", "title") for slug in load_stories())
        app.extensions["pd_study_items"] = frozenset(x for x in found if _ITEM.fullmatch(x))
    return app.extensions["pd_study_items"]


def version() -> str:
    raw = (env_get("FAIRDB_STUDY_VERSION") or "").strip()
    return raw if _VERSION.fullmatch(raw) else "draft"


def demo_version() -> str:
    raw = (env_get("FAIRDB_DEMO_VERSION") or "").strip()
    return raw if _VERSION.fullmatch(raw) else "unknown"


def token() -> str:
    """Ties the recording in the browser to this login, so the next person on a device never continues it. Not exported."""
    if "pd_study" not in session:
        session["pd_study"] = secrets.token_urlsafe(12)
    return session["pd_study"]


def _label(rule) -> str:
    return re.sub(r"<(?:[^:<>]+:)?[^<>]+>", "*", rule)


def page_label() -> str:
    """The current page as its route, with every id replaced by ``*``."""
    return _label(request.url_rule.rule) if has_request_context() and request.url_rule else ""


def recorder_visible() -> bool:
    return enabled() and has_request_context() and bool(session.get("user"))


def check(payload) -> dict:
    """``{"info": {...}, "rows": [...]}`` with only allowed content, or StudyError. Nothing is repaired: an unexpected value
    means the recorder and this list disagree, and then nothing may be stored."""
    bad = StudyError("This recording has an unexpected form, so nothing was shared. You can still download the file.")
    if not isinstance(payload, dict) or set(payload) != {"info", "rows"}:
        raise bad
    info, rows = payload["info"], payload["rows"]
    if not isinstance(info, dict) or set(info) != set(INFO) or not all(isinstance(v, str) for v in info.values()):
        raise bad
    if not (_CODE.fullmatch(info["recording"]) and info["people"] in PEOPLE and info["publish"] in ("yes", "no")
            and _VERSION.fullmatch(info["consent_version"]) and _VERSION.fullmatch(info["demo_version"])):
        raise bad
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise bad
    pages, items = {_label(r.rule) for r in current_app.url_map.iter_rules()}, known_items()
    last, out = 0, []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(COLUMNS):
            raise bad
        second, page, action, item, mission, value = row
        if type(second) is not int or not last <= second <= MAX_SECONDS:
            raise bad
        if not all(isinstance(v, str) for v in row[1:]) or page not in pages or action not in ACTIONS:
            raise bad
        if not ((item == "" or item in items) and _MISSION.fullmatch(mission)
                and re.fullmatch(ACTIONS[action], value)):
            raise bad
        last = second
        out.append(tuple(row))
    return {"info": dict(info), "rows": out}


def to_csv(recording) -> str:
    """The same file the participant downloads: information first, then one line per event."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for key in INFO:
        w.writerow(("", "", "info", key.replace("_", "-"), "", recording["info"][key]))
    w.writerows(recording["rows"])
    return buf.getvalue()


def save(recording, today=None) -> str:
    """Write the file once; the name is the code the participant keeps. The file time is set to the day only."""
    target = folder()
    if target is None:
        raise StudyError("The study is not open on this server.")
    code = recording["info"]["recording"]
    path = target / f"usage_{code}.csv"
    try:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise StudyError("This recording was already shared.") from None
    except OSError as exc:
        raise StudyError("The file could not be stored. Download it and give it to the workshop team.") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(to_csv(recording))
        day = time.mktime((today or date.today()).timetuple())
        os.utime(path, (day, day))
    except OSError as exc:
        path.unlink(missing_ok=True)                      # never leave half a file
        raise StudyError("The file could not be stored. Download it and give it to the workshop team.") from exc
    return code


def _read(path) -> dict:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        lines = list(csv.reader(fh))
    if not lines or tuple(lines[0]) != COLUMNS:
        raise StudyError(f"{Path(path).name}: not a usage file")
    info, rows = {}, []
    for second, page, action, item, mission, value in lines[1:]:
        if action == "info":
            info[item.replace("-", "_")] = value
        else:
            rows.append([int(second), page, action, item, mission, value])
    return check({"info": info, "rows": rows})


def summarise(rows) -> dict:
    """``{mission: {...}}``: visible seconds, clicks, hints, messages, errors and whether it was completed.

    Time between two events counts for the mission that was open, unless the page was hidden or changing. It is time with
    the page in view, not attention; ``longest_pause`` shows where someone may have been away or talking.
    """
    out, visible = {}, True
    done = {r[5] for r in rows if r[2] == "mission_done"}

    def entry(slug):
        return out.setdefault(slug, {"visible_seconds": 0, "longest_pause": 0, "clicks": 0, "hints": set(), "messages": 0,
                                     "errors": 0, "completed": "yes" if slug in done else "no"})
    for i, (second, _page, action, _item, mission, value) in enumerate(rows):
        if action in ("hidden", "visible", "page", "start"):
            visible = action != "hidden"
        m = entry(mission) if mission else None
        if m is not None:
            m["clicks"] += action == "click"
            m["messages"] += action == "message"
            m["errors"] += action == "error"
            if action == "hint":
                m["hints"].add(value)
            if visible and i + 1 < len(rows) and action != "stop":
                gap = rows[i + 1][0] - second
                m["visible_seconds"] += gap
                m["longest_pause"] = max(m["longest_pause"], gap)
    for slug in done:
        entry(slug)
    for m in out.values():
        m["hints"] = len(m["hints"])
    return out


def collect(source, out, publishable_only=True) -> Counter:
    """Merge the shared files into ``events.csv``, ``missions.csv`` and ``recordings.csv`` in ``out``.

    The codes are replaced by R001, R002, … in random order; ``keys.csv`` says which is which, to link questionnaires
    (a person's key is the code plus ``-1``, ``-2``, …). Keep that file apart and destroy it after linking. Files without
    permission to publish are left out unless asked for. Returns counts; unreadable files are counted, not used."""
    counts, found, withheld = Counter(), [], []
    for path in sorted(Path(source).glob("usage_*.csv")):
        try:
            rec = _read(path)
        except (StudyError, ValueError, OSError, KeyError):
            counts["unreadable"] += 1
            continue
        if publishable_only and rec["info"]["publish"] != "yes":
            counts["not_for_publication"] += 1
            withheld.append(rec["info"]["recording"])
            continue
        found.append(rec)
    random.SystemRandom().shuffle(found)
    out = Path(out)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    metrics = ("completed", "visible_seconds", "longest_pause", "clicks", "hints", "messages", "errors")
    with open(out / "events.csv", "w", encoding="utf-8", newline="") as ev, \
            open(out / "missions.csv", "w", encoding="utf-8", newline="") as mi, \
            open(out / "recordings.csv", "w", encoding="utf-8", newline="") as re_, \
            open(out / "keys.csv", "w", encoding="utf-8", newline="") as ke:
        we, wm, wr, wk = (csv.writer(f, lineterminator="\n") for f in (ev, mi, re_, ke))
        wk.writerow(("recording", "code"))
        we.writerow(("recording", *COLUMNS))
        wm.writerow(("recording", "mission", *metrics))
        wr.writerow(("recording", "people", "consent_version", "demo_version", "publish", "seconds", "stop"))
        for n, rec in enumerate(found, 1):
            rid, rows = f"R{n:03d}", rec["rows"]
            wk.writerow((rid, rec["info"]["recording"]))
            we.writerows((rid, *r) for r in rows)
            for slug, m in summarise(rows).items():
                wm.writerow((rid, slug, *(m[k] for k in metrics)))
            stop = next((r[5] for r in reversed(rows) if r[2] == "stop"), "not_said")
            wr.writerow((rid, rec["info"]["people"], rec["info"]["consent_version"], rec["info"]["demo_version"],
                         rec["info"]["publish"], rows[-1][0], stop))
        wk.writerows(("withheld", code) for code in sorted(withheld))      # only so that their keys are not taken for typing errors
    counts["recordings"] = len(found)
    return counts
