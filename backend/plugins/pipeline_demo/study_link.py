"""Link questionnaires to shared recordings by the key the participant wrote down, and score the two validated scales.

Nothing is guessed. A questionnaire is linked only when its key fits one recording exactly; every other key is listed in
``problems.csv`` for a person to check against the original form. Inputs: a CSV with the columns of ``TEMPLATE`` and the
folder written by ``demo-study-collect``. The linked table holds neither keys nor codes.
"""
from __future__ import annotations

import csv
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

__all__ = ["TEMPLATE", "LinkError", "parse_key", "sus_score", "ueq_scores", "link", "write_template"]

SUS = tuple(f"sus_{i}" for i in range(1, 11))
UEQ = tuple(f"ueq_{i}" for i in range(1, 9))
PARTS = tuple(f"part_{i}" for i in range(1, 7))
SINGLES = ("useful", "intend")
TEXTS = ("stuck", "need")
CONSENT = ("consent", "publish", "quote")
TEMPLATE = ("key", *CONSENT, "role", "experience", "use", *SUS, *UEQ, *SINGLES, *PARTS, "features", *TEXTS)
RANGES = {**dict.fromkeys(SUS, (1, 5)), **dict.fromkeys((*UEQ, *SINGLES, *PARTS), (1, 7))}
USES = ("operated", "shared", "watched", "")
CLICKS = ("missions_completed", "missions_opened", "visible_seconds", "clicks", "hints", "messages", "errors")
ANSWERS = ("role", "experience", "use", "sus", "ueq_pragmatic", "ueq_hedonic", *SINGLES, *PARTS, "features")
_KEY = re.compile(r"([A-HJ-NP-Z2-9]{8})([1-9])?")


class LinkError(ValueError):
    """The input cannot be used; the message names the row and column, never the content."""


def parse_key(text):
    """``(code, number)`` of a written key; ``(code, None)`` without a number; None when it is not a key. Case, spaces and
    dashes do not matter; no character is replaced."""
    m = _KEY.fullmatch(re.sub(r"[\s\-\u2010-\u2015_]", "", text or "").upper())
    return (m[1], int(m[2]) if m[2] else None) if m else None


def _number(row, n, column):
    raw = (row[column] or "").strip()
    if not raw or (column in PARTS and raw.lower() == "na"):     # "na": did not use or see the part
        return None
    low, high = RANGES[column]
    if not re.fullmatch(r"[0-9]", raw) or not low <= int(raw) <= high:
        raise LinkError(f"row {n}, column {column}: expected {low} to {high}, or empty")
    return int(raw)


def sus_score(answers):
    """0-100 (Brooke 1996), or None unless all ten items are answered."""
    if len(answers) != 10 or any(a is None for a in answers):
        return None
    return 2.5 * sum(a - 1 if i % 2 == 0 else 5 - a for i, a in enumerate(answers))


def ueq_scores(answers):
    """``(pragmatic, hedonic)`` from -3 to 3: the mean of items 1-4 and 5-8; None where an item is missing."""
    return tuple(None if any(a is None for a in part) else sum(part) / 4 - 4 for part in (answers[:4], answers[4:]))


def _yes(row, n, column):
    raw = (row[column] or "").strip().lower()
    if raw not in ("yes", "no", ""):
        raise LinkError(f"row {n}, column {column}: expected yes, no or empty")
    return raw == "yes"                                          # an open choice means no


def _questionnaires(path) -> list:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != TEMPLATE:
            raise LinkError("The questionnaire file must have exactly the columns of the template, in the same order.")
        out = []
        for n, row in enumerate(reader, 2):                      # the row number as a spreadsheet shows it
            if None in row or None in row.values():
                raise LinkError(f"row {n}: a different number of cells than the header")
            use = row["use"].strip().lower()
            if use not in USES:
                raise LinkError(f"row {n}, column use: expected operated, shared, watched or empty")
            values = {c: _number(row, n, c) for c in RANGES}
            rated = use != "watched"                             # the scales are for people who used the system
            pragmatic, hedonic = ueq_scores([values[c] for c in UEQ]) if rated else (None, None)
            out.append({"row": n, "key": row["key"], **{c: _yes(row, n, c) for c in CONSENT},
                        "sus_complete": all(values[c] is not None for c in SUS), "rated": rated,
                        "answers": {"role": row["role"].strip(), "experience": row["experience"].strip(), "use": use,
                                    "sus": sus_score([values[c] for c in SUS]) if rated else None,
                                    "ueq_pragmatic": pragmatic, "ueq_hedonic": hedonic,
                                    **{c: values[c] for c in (*SINGLES, *PARTS)}, "features": row["features"].strip()},
                        "texts": {c: row[c].strip() for c in TEXTS}})
    return out


def _table(path) -> list:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _recordings(folder):
    """``({code: {...}}, withheld codes)`` from the collected files."""
    folder = Path(folder)
    try:
        keys = _table(folder / "keys.csv")
        withheld = {r["code"] for r in keys if r["recording"] == "withheld"}
        code = {r["recording"]: r["code"] for r in keys if r["recording"] != "withheld"}
        out = {code[r["recording"]]: {**r, **dict.fromkeys(CLICKS, 0)} for r in _table(folder / "recordings.csv")}
        for m in _table(folder / "missions.csv"):
            rec = out[code[m["recording"]]]
            rec["missions_opened"] += 1
            rec["missions_completed"] += m["completed"] == "yes"
            for c in CLICKS[2:]:
                rec[c] += int(m[c])
    except (OSError, KeyError, ValueError) as exc:
        raise LinkError("The collected folder is incomplete. Run demo-study-collect again.") from exc
    return out, withheld


def _problem(parsed, recordings, withheld):
    """Why a readable key does not fit, or None when it fits."""
    code, number = parsed
    if code in withheld:
        return "recording_not_for_publication"
    if code not in recordings:
        near = sum(sum(a != b for a, b in zip(code, c)) == 1 for c in recordings)
        return "no_recording_one_character_differs" if near else "no_recording"
    people = recordings[code]["people"]
    if number is None:
        return None if people == "1" else "number_missing"
    return None if people == "3+" or number <= int(people) else "number_too_high"


def _cell(value):
    if value is None:
        return ""
    return f"{value:g}" if isinstance(value, float) else value


def link(questionnaires, collected, out, publishable_only=True, rng=None) -> Counter:
    """Write ``linked.csv``, ``questionnaires.csv``, ``open_answers.csv`` and ``problems.csv`` to ``out``; return counts.

    ``questionnaires.csv`` has every usable form, so the main results never depend on who wrote down a key. ``people`` in
    ``linked.csv`` is the size of the group at the device: only ``1`` means that the clicks are that person's own.
    """
    forms, (recordings, withheld) = _questionnaires(questionnaires), _recordings(collected)
    counts = Counter(forms=len(forms))
    used = [f for f in forms if f["consent"] and (f["publish"] or not publishable_only)]
    counts["no_consent"] = sum(not f["consent"] for f in forms)
    counts["not_for_publication"] = len(forms) - counts["no_consent"] - len(used)
    parsed, problems, claimed = {}, [], defaultdict(list)
    # duplicates are judged over all forms with consent: a second form may not disappear because it may not be published
    for f in forms:
        if not f["consent"]:
            continue
        if not f["key"].strip():
            if f in used:
                counts["no_key"] += 1
            continue
        key = parse_key(f["key"])
        if key is None:
            problems.append((f["row"], "not_a_key"))
            continue
        reason = _problem(key, recordings, withheld)
        if reason:
            problems.append((f["row"], reason))
            continue
        if key[1] is None:
            key = (key[0], 1)                                    # one person at the device: the number adds nothing
        parsed[f["row"]] = key
        claimed[key].append(f["row"])
    for key, rows in claimed.items():
        if len(rows) > 1:
            problems += [(n, "key_used_twice") for n in rows]
            for n in rows:
                del parsed[n]
    (rng or random.SystemRandom()).shuffle(used)                 # the order must not show who handed in first
    out = Path(out)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)

    def writer(name):
        fh = open(out / name, "w", encoding="utf-8", newline="")
        return fh, csv.writer(fh, lineterminator="\n")
    (f1, linked), (f2, every), (f3, texts), (f4, probs) = map(
        writer, ("linked.csv", "questionnaires.csv", "open_answers.csv", "problems.csv"))
    with f1, f2, f3, f4:
        linked.writerow(("person", *ANSWERS, "recording", "people", "stop", *CLICKS))
        every.writerow(("person", "linked", *ANSWERS))
        texts.writerow(("person", "may_be_quoted", *TEXTS))
        probs.writerow(("row_in_questionnaire_file", "reason"))
        for i, f in enumerate(used, 1):
            person, answers = f"P{i:03d}", [_cell(f["answers"][c]) for c in ANSWERS]
            key = parsed.get(f["row"])
            every.writerow((person, "yes" if key else "no", *answers))
            if any(f["texts"].values()):
                texts.writerow((person, "yes" if f["quote"] else "no", *f["texts"].values()))
            counts["sus_scored"] += f["answers"]["sus"] is not None
            counts["sus_incomplete"] += f["rated"] and not f["sus_complete"]
            counts["only_watched"] += not f["rated"]
            if key:
                rec = recordings[key[0]]
                linked.writerow((person, *answers, rec["recording"], rec["people"], rec["stop"], *(rec[c] for c in CLICKS)))
                counts["linked"] += 1
                counts["linked_alone"] += rec["people"] == "1"
        probs.writerows(sorted(problems))
    counts["problems"] = len(problems)
    counts["recordings_without_questionnaire"] = len(recordings) - len(
        {parsed[f["row"]][0] for f in used if f["row"] in parsed})
    return counts


def write_template(path) -> None:
    with open(path, "x", encoding="utf-8", newline="") as fh:
        csv.writer(fh, lineterminator="\n").writerow(TEMPLATE)
