"""The FAIR self-assessment: 15 explicit checks, one per sub-principle (F1-F4, A1, A1.1, A1.2, A2, I1-I3, R1-R1.3).

Each check reads a ``View`` and returns a credit (1, 0.5 or 0), a fixed sentence saying why, and a hint saying what to
do next. Weights add up to 100; the score is the weighted credit rounded to a whole number. This is a self-assessment
of what this platform can see, not a certification: a local identifier, for example, can never earn full credit for F1,
and metadata deleted with its dataset can never earn full credit for A2.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import datacite, jsonld, sources
from .metadata import EMAIL, RICH_FIELDS, URL, has_words, missing_mandatory, rich_count
from .view import View, external_concepts, non_identifier_entries

__all__ = ["WEIGHTS", "Result", "Assessment", "assess", "THRESHOLDS", "score_of"]

WEIGHTS = {"F1": 7, "F2": 7, "F3": 6, "F4": 7, "A1": 7, "A1.1": 6, "A1.2": 7, "A2": 6,
           "I1": 7, "I2": 7, "I3": 6, "R1": 7, "R1.1": 7, "R1.2": 7, "R1.3": 6}
assert sum(WEIGHTS.values()) == 100

# Text must also say something: description 8, provenance 5, conditions 5 and community standard 2 distinct words
# (``metadata.MIN_WORDS``); a repeated character or one word never counts. These checks cannot tell whether the words are true.
THRESHOLDS = dict(description_min=50, subjects_min=3, provenance_min=50, conditions_min=20,
                  rich_full=6, rich_half=4, dictionary_full=0.5, dictionary_half=0.25)


@dataclass(frozen=True)
class Result:
    principle: str
    credit: float
    why: str
    hint: str

    @property
    def points(self) -> float:
        return WEIGHTS[self.principle] * self.credit


@dataclass(frozen=True)
class Assessment:
    score: int
    results: tuple

    def as_json(self) -> list:
        return [{"principle": r.principle, "credit": r.credit, "weight": WEIGHTS[r.principle], "why": r.why,
                 "hint": r.hint} for r in self.results]


def score_of(results) -> int:
    return min(100, max(0, math.floor(sum(r.points for r in results) + 0.5)))


def _says(text, field, minimum) -> bool:
    return len(text or "") >= THRESHOLDS[minimum] and has_words(text, field)


def _http(view):
    return bool(re.match(r"^https?://", view.landing_url or ""))


def _f1(v):
    if not v.identifier:
        return 0, "No identifier has been assigned.", "Get a local identifier on the score page (it needs a licence or access choice first)."
    return 0.5, "A local identifier exists. It is unique on this platform but not registered with a global resolver.", \
        "A registered identifier (a DOI from DataCite) would make this complete; that is out of scope here."


def _f2(v):
    md = v.metadata
    if md is None or missing_mandatory(md):
        return 0, "The mandatory descriptive properties are not all filled in.", \
            "Fill in the title, creators, publisher and publication year."
    rich = _says(md.description, "description", "description_min") and len(md.subjects) >= THRESHOLDS["subjects_min"]
    if rich:
        return 1, "Title, creators, publisher, year, a description (50 characters, 8 different words) and at least 3 subjects are present.", ""
    return 0.5, "The mandatory properties are present but the description is short or has too few different words, or there are fewer than 3 subjects.", \
        "Write a description of at least 50 characters and 8 different words, and add at least 3 subjects."


def _f3(v):
    if v.metadata is not None and v.identifier:
        return 1, "The saved metadata, the landing page and the DataCite export all carry the identifier.", ""
    return 0, "The metadata does not carry an identifier yet.", "Save the metadata, then get an identifier."


def _f4(v):
    md = v.metadata
    if md is None or not md.title:
        return 0, "The dataset has no title, so the platform search cannot find it by description.", "Save a title and subjects."
    if md.subjects:
        return 1, "The title and subjects are indexed by the platform search.", ""
    return 0.5, "The title is indexed by the platform search but there are no subjects.", "Add subjects: people search with them."


def _a1(v):
    if not v.identifier:
        return 0, "There is no identifier to retrieve the dataset by.", "Get an identifier."
    if v.public_url_configured and _http(v):
        return 1, "The identifier resolves to a landing page at the public address this platform was configured with.", ""
    if _http(v):
        return 0.5, "A landing page exists, but its address is only the one this request came in on: the platform was not told its public address.", \
            "Set FAIRDB_PUBLIC_URL to the address people reach this platform at (not localhost)."
    return 0, "No landing page address is available.", "Get an identifier."


def _a11(v):
    if v.identifier and _http(v):
        return 1, "The landing page is served over HTTP(S), an open, free and universally implementable protocol.", ""
    return 0, "No landing page address over HTTP(S) is available yet.", "Get an identifier."


def _a12(v):
    md = v.metadata
    if md is None or not md.access:
        return 0, "It is not stated how the data can be accessed.", "Choose open access with a licence, or access on request."
    if md.access == "open":
        return 1, "Open access with a licence: no authentication is needed.", ""
    ok = _says(md.access_conditions, "access_conditions", "conditions_min") \
        and bool(EMAIL.fullmatch(md.access_contact) or URL.fullmatch(md.access_contact))
    if ok:
        return 1, "Access on request, with the conditions and a contact stated. The landing page needs a login.", ""
    return 0.5, "Access on request is chosen but the conditions or the contact are missing or too short.", \
        "State the conditions (20 characters and 5 different words or more) and a contact."


def _a2(v):
    return 0, "The metadata is deleted together with the dataset, so it cannot stay available when the data is gone.", \
        "Keeping metadata after the data is removed needs a registry such as DataCite; this local demo cannot do that."


def _i1(v):
    """Half for a metadata record that DataCite and schema.org can carry; half for a data dictionary whose columns map to
    concept identifiers (read from the dataset's own standardisation, not produced by this code)."""
    record = v.metadata is not None and not datacite.problems(v) and not jsonld.check_vocabulary(jsonld.build(v))
    vocabulary = bool(external_concepts(list(v.dictionary)))
    credit = 0.5 * record + 0.5 * vocabulary
    if credit == 1:
        return 1, "The DataCite record is complete and the data dictionary maps columns to concept identifiers.", ""
    hints = []
    if not record:
        hints.append("complete the description and get an identifier")
    if not vocabulary:
        hints.append("standardise the dataset so its columns map to standard terms")
    return credit, ("A complete record is there; the columns have no concept identifiers." if record else
                    "Columns map to concept identifiers; the metadata record is not complete." if vocabulary else
                    "Neither a complete record nor concept identifiers for the columns."), "; ".join(hints).capitalize() + "."


def _i2(v):
    entries = non_identifier_entries(list(v.dictionary))
    if not entries:
        return 0, "There is no data dictionary: the columns are not mapped to standard terms.", "Standardise the dataset (Act 2): map its columns to standard terms."
    share = len(external_concepts(list(v.dictionary))) / len(entries)
    if share >= THRESHOLDS["dictionary_full"]:
        return 1, f"{share:.0%} of the non-identifier columns map to a standard term with an external identifier.", ""
    if share >= THRESHOLDS["dictionary_half"]:
        return 0.5, f"Only {share:.0%} of the non-identifier columns map to a standard term with an external identifier.", "Map more columns to standard terms."
    return 0, f"Only {share:.0%} of the non-identifier columns map to a standard term.", "Map more columns to standard terms."


def _i3(v):
    md = v.metadata
    if md is not None and md.related:
        return 1, "The metadata has qualified references (identifier, type and relation) to other resources.", ""
    if v.derived_link:
        return 0.5, "The dataset is linked to a standardised copy or an original on this platform, but no reference is in the metadata.", \
            "Add a related identifier with its relation type."
    return 0, "The metadata refers to no other resource.", "Add a related identifier (for example the protocol or a paper) with its relation type."


def _r1(v):
    n = rich_count(v.metadata) if v.metadata is not None else 0
    if n >= THRESHOLDS["rich_full"]:
        return 1, f"{n} of the {len(RICH_FIELDS)} optional attributes are filled in.", ""
    if n >= THRESHOLDS["rich_half"]:
        return 0.5, f"{n} of the {len(RICH_FIELDS)} optional attributes are filled in; 6 earn full credit.", \
            "Fill in more of: subjects, description, language, funding, related identifiers, provenance, community standard, access."
    return 0, f"Only {n} of the {len(RICH_FIELDS)} optional attributes are filled in.", "Fill in more descriptive attributes."


def _r11(v):
    md = v.metadata
    if md is not None and md.access == "open" and sources.licence(md.licence):
        return 1, "A standard licence (SPDX) is stated.", ""
    if md is not None and md.access == "on_request" and _says(md.access_conditions, "access_conditions", "conditions_min"):
        return 0.5, "Conditions of use are stated but there is no standard licence.", "A standard licence earns full credit; personal data is rarely open, so this may be the honest answer."
    return 0, "No usage licence or conditions are stated.", "Choose a licence, or state the conditions of access."


def _r12(v):
    md = v.metadata
    text = md is not None and _says(md.provenance, "provenance", "provenance_min")
    machine = v.processing_recorded
    if text and machine:
        return 1, "A provenance statement is written and the processing is recorded (the standardisation report).", ""
    if text or machine:
        return 0.5, "Either the provenance statement or the recorded processing is present, not both.", \
            "Write where the data came from (50 characters and 5 different words or more) and standardise the dataset so its processing is recorded."
    return 0, "There is no provenance statement and no recorded processing.", "Write where the data came from and standardise the dataset."


def _r13(v):
    entries = non_identifier_entries(list(v.dictionary))
    if not entries:
        return 0, "There is no data dictionary, so no community standards are recorded.", "Standardise the dataset."
    numeric = [d for d in entries if d.get("type") == "number" and d.get("role") == "measurement"]
    units = all(d.get("unit_ucum") for d in numeric)
    if units and external_concepts(list(v.dictionary)):
        return 1, "Numeric columns have UCUM units and at least one column uses a standard identifier.", ""
    return 0.5, "A dictionary exists but some numeric columns lack a unit or no column has a standard identifier.", "Give every numeric column a unit and map columns to standard terms."


CHECKS = {"F1": _f1, "F2": _f2, "F3": _f3, "F4": _f4, "A1": _a1, "A1.1": _a11, "A1.2": _a12, "A2": _a2,
          "I1": _i1, "I2": _i2, "I3": _i3, "R1": _r1, "R1.1": _r11, "R1.2": _r12, "R1.3": _r13}
assert tuple(CHECKS) == tuple(WEIGHTS)


def assess(view: View) -> Assessment:
    results = []
    for principle, fn in CHECKS.items():
        credit, why, hint = fn(view)
        results.append(Result(principle, credit, why, hint))
    return Assessment(score_of(results), tuple(results))
