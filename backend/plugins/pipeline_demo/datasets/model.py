"""Data classes shared by the generators. Everything is plain strings, so the CSV bytes are exact."""
from __future__ import annotations

from dataclasses import dataclass

ROLES = ("main", "held_back", "party")


def _check_role(role):
    if role not in ROLES:
        raise ValueError(f"site role must be one of {ROLES}, not {role!r}")


@dataclass(frozen=True)
class SiteRef:
    """A site's name and role, known without generating any data."""
    name: str
    role: str

    def __post_init__(self):
        _check_role(self.role)


@dataclass(frozen=True)
class Site:
    """One site's table. ``rows[i][0]`` is the patient ID; ``len(row) == 1 + len(columns)``."""
    name: str
    role: str
    patient_col: str
    columns: tuple
    rows: tuple

    def __post_init__(self):
        _check_role(self.role)
        width = len(self.columns) + 1
        for i, row in enumerate(self.rows):
            if len(row) != width:
                raise ValueError(f"{self.name}: row {i + 1} has {len(row)} values, expected {width}")


@dataclass(frozen=True)
class GeneratedDataset:
    key: str
    sites: tuple
