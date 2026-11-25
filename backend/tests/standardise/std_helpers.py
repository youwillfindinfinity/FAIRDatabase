"""Shared stubs and data for the standardise page tests (no database)."""
import uuid

from plugins.pipeline_demo.datasets import pfas
from src.dashboard.helpers import _clean_identifier
from src.standardise import headers
from src.standardise.pipeline import Mapping

USER = str(uuid.uuid4())
SOURCE = {"id": 7, "table_name": "t_p1", "main_table": "t", "description": "d", "origin": "o"}
SITE = next(s for s in pfas.build().sites if s.name == "Harbourview Clinic")
HEADER = [_clean_identifier(c) for c in SITE.columns]
ROWS = [list(r[1:]) for r in SITE.rows]
PATIENTS = [r[0] for r in SITE.rows]
SUGGESTED = [Mapping(c, s.concept, s.unit) for c, s in headers.suggest_columns(HEADER).items()]


class Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False


class DB:
    def __init__(self): self.commits = self.rollbacks = 0
    def cursor(self): return Cur()
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1
    def close(self): pass


def form_for_suggestions():
    return {f"concept__{m.column}": m.concept for m in SUGGESTED}


def flashed(client):
    with client.session_transaction() as s:
        return [m for _, m in s.get("_flashes", [])]
