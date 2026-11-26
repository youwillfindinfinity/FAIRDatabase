"""What the assessment and the exports look at: one dataset's metadata, identifier and standardisation facts.

Plain data, built by ``store.load_view``; the checks never touch a database.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .metadata import Metadata

__all__ = ["View", "external_concepts", "non_identifier_entries"]


@dataclass(frozen=True)
class View:
    dataset_id: int
    metadata: Metadata | None = None            # None: nothing saved yet
    identifier: str = ""                        # "fairdb:..." once minted
    landing_url: str = ""                       # absolute URL of the landing page (empty without an identifier)
    public_url_configured: bool = False         # True only when FAIRDB_PUBLIC_URL is set, well formed and not local
    dictionary: tuple = ()                      # data dictionary of the dataset (or of its standardised copy)
    processing_recorded: bool = False           # a standardisation report exists
    derived_link: bool = False                  # this dataset is a copy of, or has a copy in, another dataset here


def non_identifier_entries(dictionary) -> list:
    return [d for d in dictionary if d.get("role") != "identifier"]


def external_concepts(dictionary) -> list:
    """Dictionary entries with an external identifier that was verified (an unverified searched term does not count)."""
    return [d for d in non_identifier_entries(dictionary) if d.get("code") and d.get("verified") is not False]
