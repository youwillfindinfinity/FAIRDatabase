"""Shared data for the GDPR tests: the PFAS sites as they look after Act 2 (standardised, negatives set to missing).

The constants every test file needs (USER, SOURCE, HEADER, PATIENTS, ROWS) live here and are imported from here, never from
``conftest``: another conftest of the same name could be the one Python finds first (``plugins`` before ``tests/gdpr``).
The conftest holds fixtures only.
"""
import uuid

from plugins.pipeline_demo.datasets import pfas
from src.dashboard.helpers import _clean_identifier
from src.standardise import headers, pipeline
from src.standardise.pipeline import Mapping

QI = ("birth_date", "postcode", "delivery_date")


def standardised(site_name):
    """(patient column, header, patient keys, rows) of one PFAS site after the standardisation of Act 2."""
    site = next(s for s in pfas.build().sites if s.name == site_name)
    header = [_clean_identifier(c) for c in site.columns]
    rows = [list(r[1:]) for r in site.rows]
    maps = [Mapping(c, s.concept, s.unit) for c, s in headers.suggest_columns(header).items()]
    analysis = pipeline.analyse(header, rows, maps)
    out = pipeline.apply(analysis, maps, {g.key: "missing" for g in analysis.groups.values()}, site.patient_col)
    keys = [site.rows[i][0] for i in out.kept]
    rows = [["" if v is None else v for v in r] for r in out.rows]      # as the store hands rows back: missing is ""
    return site.patient_col, out.header, keys, rows


def columns(header, rows, names=QI):
    pos = {c: i for i, c in enumerate(header)}
    return {n: [r[pos[n]] for r in rows] for n in names}


USER = str(uuid.uuid4())
SOURCE = {"id": 7, "table_name": "t_p1", "main_table": "t", "description": "d", "origin": "o"}


SITES = ("St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic", "Northgate Hospital")

PATIENT_COL, HEADER, PATIENTS, ROWS = standardised("Harbourview Clinic")
