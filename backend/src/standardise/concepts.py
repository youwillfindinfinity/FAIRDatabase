"""Load the concept dictionary: ``specs.py`` (what each concept is) joined with ``data/concepts.tsv``
(its external identifier, written by ``tools/build_concepts.py``). Offline; nothing is fetched here."""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .specs import KINDS, ONTOLOGIES, SPECS

__all__ = ["Concept", "ConceptError", "concepts", "get", "by_alias", "loinc_notice", "licences", "credit_line",
           "ID_FILE", "NOTICE_FILE"]

ID_FILE = Path(__file__).resolve().parent / "data" / "concepts.tsv"
NOTICE_FILE = Path(__file__).resolve().parent / "data" / "loinc_notice.txt"
NO_UNIT_KINDS = ("demographic", "date", "identifier", "unit", "specimen")


class ConceptError(RuntimeError):
    """The dictionary is inconsistent or the identifier file is missing; run tools/build_concepts.py."""


@dataclass(frozen=True)
class Concept:
    key: str
    display: str
    kind: str
    value: str                 # number | sex_code | iso_date | text | id | none
    unit: str | None           # UCUM code
    min: object                # float, date or None
    max: object
    specimen: str | None
    aliases: tuple
    ontology: str | None
    code: str | None           # CURIE, e.g. CHEBI:35549; None for a local concept
    code_label: str | None     # the label the identifier matched in its source

    @property
    def system(self):
        return self.code.split(":", 1)[0] if self.code else None


def _read_ids(path):
    ids = {}
    if not path.is_file():
        raise ConceptError(f"{path} is missing: run src/standardise/tools/build_concepts.py (needs internet)")
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 4:
            raise ConceptError(f"bad line in {path.name}: {line!r}")
        ids[parts[0]] = (parts[2], parts[3])
    return ids


def _bound(value, kind_of_value, today):
    if value is None:
        return None
    if kind_of_value == "iso_date":
        return today if value == "today" else datetime.date.fromisoformat(value)
    return float(value)


@lru_cache(maxsize=None)
def _load(today):
    ids = _read_ids(ID_FILE)
    out = {}
    for s in SPECS:
        if s["kind"] not in KINDS or (s["ontology"] and s["ontology"] not in ONTOLOGIES):
            raise ConceptError(f"bad spec for {s['key']!r}")
        code, label = (None, None)
        if s["ontology"]:
            if s["key"] not in ids:
                raise ConceptError(f"no identifier for {s['key']!r}: run tools/build_concepts.py")
            code, label = ids[s["key"]]
        out[s["key"]] = Concept(
            key=s["key"], display=s["display"], kind=s["kind"], value=s["value"], unit=s["unit"],
            min=_bound(s["min"], s["value"], today), max=_bound(s["max"], s["value"], today),
            specimen=s["specimen"], aliases=tuple(s["aliases"]), ontology=s["ontology"], code=code, code_label=label)
    return out


def concepts(today=None) -> dict:
    """Every concept by key. ``today`` fixes what "today" means in date ranges (default: the real date)."""
    return dict(_load(today or datetime.date.today()))


def get(key, today=None):
    return concepts(today).get(key)


@lru_cache(maxsize=None)
def _alias_index():
    index = {}
    for c in _load(datetime.date.today()).values():
        for a in c.aliases:
            if index.setdefault(a, c.key) != c.key:
                raise ConceptError(f"alias {a!r} belongs to two concepts")
    return index


def by_alias(header_key):
    """The concept key for an exact alias (lower case letters and digits), or None."""
    return _alias_index().get(header_key)


def loinc_notice() -> str:
    """The LOINC copyright notice that the LOINC licence requires wherever LOINC codes are shown.

    The text is copied verbatim from https://loinc.org/license/ into ``data/loinc_notice.txt``
    (lines starting with ``#`` are comments). Empty when the file is missing; a test guards that.
    """
    try:
        lines = NOTICE_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return " ".join(l.strip() for l in lines if l.strip() and not l.startswith("#"))


_SOURCE_NAMES = {"CHEBI": "ChEBI", "PATO": "PATO", "UBERON": "UBERON", "NCBITaxon": "NCBI Taxonomy"}


def licences() -> dict:
    """{ontology: (licence name, licence url)} as read from OLS4 by the builder (``#licence`` lines of the file)."""
    out = {}
    if ID_FILE.is_file():
        for line in ID_FILE.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if parts[0] == "#licence" and len(parts) == 4:
                out[parts[1]] = (parts[2], parts[3])
    return out


def credit_line(systems) -> str:
    """The attribution for the ontologies whose identifiers appear (``systems`` such as CHEBI, UBERON), or ''."""
    lic = licences()
    parts = []
    for system in dict.fromkeys(s for s in systems if s in _SOURCE_NAMES):
        name, _ = lic.get(system.lower(), (None, None))
        parts.append(f"{_SOURCE_NAMES[system]} ({name})" if name else _SOURCE_NAMES[system])
    return ("Term identifiers from " + ", ".join(parts) + ". Each ontology's licence applies to its terms.") if parts else ""
