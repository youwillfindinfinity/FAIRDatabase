"""Readers for the vendored reference files in ``data/`` (written by ``tools/build_sources.py``).

Nothing here is fetched at run time. A missing or malformed file raises ``SourceError`` with the command to run.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .wanted import FAIR_IDS, LICENCES

__all__ = ["SourceError", "Licence", "licences", "licence", "principle_texts", "datacite_rows", "datacite_values",
           "schemaorg_pairs", "DATA_DIR"]

DATA_DIR = Path(__file__).resolve().parent / "data"


class SourceError(RuntimeError):
    """A vendored file is missing or malformed; run src/fair/tools/build_sources.py (needs internet)."""


def _rows(name, columns):
    path = DATA_DIR / name
    if not path.is_file():
        raise SourceError(f"{path.name} is missing: run src/fair/tools/build_sources.py (needs internet)")
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != columns:
            raise SourceError(f"bad line in {path.name}")
        out.append(tuple(parts))
    return out


@dataclass(frozen=True)
class Licence:
    id: str
    name: str
    url: str


@lru_cache(maxsize=None)
def licences() -> tuple:
    found = {r[0]: Licence(*r) for r in _rows("licences.tsv", 3)}
    if set(found) != set(LICENCES):
        raise SourceError("licences.tsv does not match the licences the code offers: rebuild it")
    return tuple(found[i] for i in LICENCES)


def licence(spdx_id):
    return next((l for l in licences() if l.id == spdx_id), None)


@lru_cache(maxsize=None)
def principle_texts() -> dict:
    found = dict(_rows("fair_principles.tsv", 2))
    if tuple(found) != FAIR_IDS:
        raise SourceError("fair_principles.tsv does not hold the 15 sub-principles in order: rebuild it")
    return found


@lru_cache(maxsize=None)
def datacite_rows() -> tuple:
    return tuple(_rows("datacite.tsv", 2))


def datacite_values(kind) -> tuple:
    return tuple(v for k, v in datacite_rows() if k == kind)


@lru_cache(maxsize=None)
def schemaorg_pairs() -> frozenset:
    return frozenset(_rows("schemaorg.tsv", 2))
