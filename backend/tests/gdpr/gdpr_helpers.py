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


class BudgetCur:
    """Answers the lineage and the atomic UPDATE with real float arithmetic: ``budgets = {dataset id: [total, spent]}``."""

    def __init__(self, budgets, lineage=None):
        self.budgets, self.lineage = budgets, lineage if lineage is not None else sorted(budgets)
        self.sql, self.params, self.rows = [], [], []
        self.saved = None
        self.fail_lineage = None

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        if text.startswith("SELECT to_regclass"):
            self.rows = [("_fd.fl_epsilon_budget",)]
        elif text.startswith("SAVEPOINT"):
            self.saved = {k: list(v) for k, v in self.budgets.items()}
        elif text.startswith("ROLLBACK TO SAVEPOINT"):
            for k, v in self.saved.items():
                self.budgets[k][:] = v
        elif text.startswith("WITH RECURSIVE"):
            if self.fail_lineage:
                raise self.fail_lineage
            self.rows = [(i, self.budgets[i][0], self.budgets[i][1]) for i in self.lineage if i in self.budgets]
        elif text.startswith("UPDATE _fd.fl_epsilon_budget"):
            amount, ds, _, tolerance = params
            total, spent = self.budgets[ds]
            if spent + amount <= total + tolerance:
                self.budgets[ds][1] = spent + amount
                self.rows = [(self.budgets[ds][1],)]
            else:
                self.rows = []

    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return list(self.rows)


class CtxCur:
    """Wraps a stub cursor so it can be used in a ``with`` block like a real one."""

    def __init__(self, cur): self.cur = cur
    def __enter__(self): return self.cur
    def __exit__(self, *a): return False
