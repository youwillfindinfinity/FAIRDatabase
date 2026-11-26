"""Dataset metadata (DataCite properties) and the form that fills it. Pure: no database, no Flask.

``parse_form`` returns the metadata and a list of fixed, plain error sentences. An error never repeats what the
user typed. Property names follow the DataCite Metadata Schema (the vendored ``datacite.tsv``).
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field

from . import sources

__all__ = ["Creator", "Related", "Funding", "Metadata", "DESCRIBE_FIELDS", "RICH_FIELDS", "parse_form", "filled_fields",
           "missing_mandatory", "rich_count", "ACCESS", "MAX_CREATORS", "MAX_SUBJECTS", "MAX_RELATED", "MAX_FUNDING",
           "MIN_WORDS", "word_count", "has_words"]

ACCESS = ("open", "on_request")
MAX_CREATORS, MAX_SUBJECTS, MAX_RELATED, MAX_FUNDING = 10, 20, 10, 10
LIMITS = dict(title=300, publisher=200, description=4000, language=35, provenance=3000, community_standard=300,
              access_conditions=2000, access_contact=200, subject=100, creator=200, affiliation=200,
              related=300, funder=200, award=100)
# ORCID: ASCII digits only, and the format only. The ISO 7064 MOD 11-2 checksum is NOT checked: ORCID's own
# documentation could not be read while this was written (support.orcid.org answered 403), so the rule is not
# confirmed from its source.
ORCID = re.compile(r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]", re.ASCII)
YEAR = re.compile(r"[0-9]{4}", re.ASCII)
LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*", re.ASCII)
EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}")
URL = re.compile(r"https?://[^\s<>\"']{3,190}")
# Anything outside the XML 1.0 "Char" range (tab, line feed, carriage return, U+0020-U+D7FF, U+E000-U+FFFD,
# U+10000-U+10FFFF) would make the DataCite XML ill-formed: C0 controls, lone surrogates, U+FFFE and U+FFFF.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")

# Text that has to say something: at least this many DISTINCT words (tokens that contain a letter), per field. These
# are minimums that stop a repeated character or one word from counting; they do not judge whether the text is true.
MIN_WORDS = dict(description=8, provenance=5, access_conditions=5, community_standard=2)


def word_count(text) -> int:
    """Distinct words (case-insensitive, edge punctuation removed) that contain at least two letters."""
    words = set()
    for token in str(text or "").split():
        token = token.strip("\"'()[]{}<>.,;:!?-_/\\").lower()
        if sum(c.isalpha() for c in token) >= 2:
            words.add(token)
    return len(words)


def has_words(text, field) -> bool:
    return word_count(text) >= MIN_WORDS[field]

# The fields the "Describe the dataset" mission counts (design 4.2, event fair.metadata_saved).
DESCRIBE_FIELDS = ("title", "creators", "publisher", "publication_year", "subjects", "description",
                   "related", "funding", "language")
# The attributes counted for FAIR R1 ("a plurality of accurate and relevant attributes").
RICH_FIELDS = ("subjects", "description", "language", "funding", "related", "provenance", "community_standard", "access")


@dataclass(frozen=True)
class Creator:
    name: str
    orcid: str = ""
    affiliation: str = ""


@dataclass(frozen=True)
class Related:
    identifier: str
    identifier_type: str
    relation_type: str


@dataclass(frozen=True)
class Funding:
    funder: str
    award: str = ""


@dataclass(frozen=True)
class Metadata:
    title: str = ""
    publisher: str = ""
    publication_year: int | None = None
    description: str = ""
    language: str = ""
    creators: tuple = ()
    subjects: tuple = ()
    related: tuple = ()
    funding: tuple = ()
    provenance: str = ""
    community_standard: str = ""
    access: str = ""                    # open | on_request | "" (not chosen yet)
    licence: str = ""                   # SPDX identifier when access is open
    access_conditions: str = ""
    access_contact: str = ""


def filled_fields(md: Metadata) -> int:
    """How many of ``DESCRIBE_FIELDS`` hold something."""
    return sum(1 for f in DESCRIBE_FIELDS if getattr(md, f) not in ("", None, ()))


def rich_count(md: Metadata) -> int:
    """Optional attributes that hold something; the free-text ones must also say something (see ``MIN_WORDS``)."""
    n = 0
    for f in RICH_FIELDS:
        value = getattr(md, f)
        if value in ("", None, ()):
            continue
        if f in MIN_WORDS and not has_words(value, f):
            continue
        n += 1
    return n


def missing_mandatory(md: Metadata) -> list:
    """DataCite mandatory properties that the metadata cannot yet supply (identifier and resource type excluded:
    the platform supplies those)."""
    out = []
    if not md.title:
        out.append("title")
    if not md.creators:
        out.append("creators")
    if not md.publisher:
        out.append("publisher")
    if not md.publication_year:
        out.append("publication_year")
    return out


def _text(form, name, limit, errors, label, multiline=False):
    value = (form.get(name) or "").strip()
    if _CONTROL.search(value) or (not multiline and ("\n" in value or "\r" in value)):
        errors.append(f"{label} contains characters that are not allowed.")
        return ""
    if len(value) > limit:
        errors.append(f"{label} is too long (at most {limit} characters).")
        return ""
    return value


def _rows(form, prefix, fields, count):
    for i in range(count):
        row = {f: (form.get(f"{prefix}_{f}_{i}") or "").strip() for f in fields}
        if any(row.values()):
            yield i, row


def parse_form(form, this_year=None):
    """(Metadata, errors) from submitted form fields. ``errors`` are fixed sentences; the metadata holds only valid parts."""
    this_year = this_year or datetime.date.today().year
    errors = []
    title = _text(form, "title", LIMITS["title"], errors, "The title")
    publisher = _text(form, "publisher", LIMITS["publisher"], errors, "The publisher")
    description = _text(form, "description", LIMITS["description"], errors, "The description", multiline=True)
    provenance = _text(form, "provenance", LIMITS["provenance"], errors, "The provenance", multiline=True)
    standard = _text(form, "community_standard", LIMITS["community_standard"], errors, "The community standard")
    conditions = _text(form, "access_conditions", LIMITS["access_conditions"], errors, "The access conditions", multiline=True)
    contact = _text(form, "access_contact", LIMITS["access_contact"], errors, "The access contact")
    language = _text(form, "language", LIMITS["language"], errors, "The language")
    if language and not LANGUAGE.fullmatch(language):
        errors.append("The language must be a code such as en or nl.")
        language = ""
    year_text = (form.get("publication_year") or "").strip()
    year = None
    if year_text:
        if YEAR.fullmatch(year_text) and 1900 <= int(year_text) <= this_year + 1:
            year = int(year_text)
        else:
            errors.append(f"The publication year must be between 1900 and {this_year + 1}.")
    creators = []
    for _, r in _rows(form, "creator", ("name", "orcid", "affiliation"), MAX_CREATORS):
        if not r["name"]:
            errors.append("Every creator needs a name.")
            continue
        if len(r["name"]) > LIMITS["creator"] or len(r["affiliation"]) > LIMITS["affiliation"] \
                or _CONTROL.search(r["name"] + r["affiliation"]):
            errors.append("A creator name or affiliation is too long or contains characters that are not allowed.")
            continue
        if r["orcid"] and not ORCID.fullmatch(r["orcid"]):
            errors.append("An ORCID must look like 0000-0002-1825-0097.")
            continue
        creators.append(Creator(r["name"], r["orcid"], r["affiliation"]))
    raw_subjects = re.split(r"[\n;]", form.get("subjects") or "")
    subjects, seen = [], set()
    for s in (x.strip() for x in raw_subjects):
        if not s or s.lower() in seen:
            continue
        if len(s) > LIMITS["subject"] or _CONTROL.search(s):
            errors.append(f"A subject is too long (at most {LIMITS['subject']} characters) or has characters that are not allowed.")
            continue
        seen.add(s.lower())
        subjects.append(s)
    if len(subjects) > MAX_SUBJECTS:
        errors.append(f"At most {MAX_SUBJECTS} subjects.")
        subjects = subjects[:MAX_SUBJECTS]
    id_types, relations = sources.datacite_values("enum:relatedIdentifierType"), sources.datacite_values("enum:relationType")
    related = []
    for _, r in _rows(form, "related", ("id", "type", "rel"), MAX_RELATED):
        if not (r["id"] and r["type"] in id_types and r["rel"] in relations) or len(r["id"]) > LIMITS["related"] \
                or _CONTROL.search(r["id"]):
            errors.append("Every related identifier needs the identifier, its type and the relation, all from the lists.")
            continue
        related.append(Related(r["id"], r["type"], r["rel"]))
    funding = []
    for _, r in _rows(form, "funding", ("funder", "award"), MAX_FUNDING):
        if not r["funder"] or len(r["funder"]) > LIMITS["funder"] or len(r["award"]) > LIMITS["award"] \
                or _CONTROL.search(r["funder"] + r["award"]):
            errors.append("Every funding entry needs a funder name (and an award number of at most 100 characters).")
            continue
        funding.append(Funding(r["funder"], r["award"]))
    access = (form.get("access") or "").strip()
    licence = (form.get("licence") or "").strip()
    if access and access not in ACCESS:
        errors.append("Choose open access with a licence, or access on request.")
        access = ""
    if access == "open":
        if sources.licence(licence) is None:
            errors.append("Choose a licence from the list for open access.")
            access, licence = "", ""
    else:
        licence = ""
    contact_ok = bool(EMAIL.fullmatch(contact) or URL.fullmatch(contact))
    if access == "on_request" and not (conditions and contact_ok):
        errors.append("Access on request needs the conditions and a contact (an e-mail address or a web address).")
    elif contact and not contact_ok:
        errors.append("The access contact must be an e-mail address or a web address.")
    if contact and not contact_ok:
        contact = ""
    if access != "on_request":
        conditions = conditions if access == "" else ""
    md = Metadata(title=title, publisher=publisher, publication_year=year, description=description, language=language,
                  creators=tuple(creators), subjects=tuple(subjects), related=tuple(related), funding=tuple(funding),
                  provenance=provenance, community_standard=standard, access=access, licence=licence,
                  access_conditions=conditions, access_contact=contact)
    return md, errors
