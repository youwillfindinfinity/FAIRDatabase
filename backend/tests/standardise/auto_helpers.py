"""The PFAS sites as uploaded (stored column names), and what the pages' default choices make of them."""
from plugins.pipeline_demo.datasets import pfas
from src.dashboard.helpers import _clean_identifier
from src.standardise import auto, headers, pipeline
from src.standardise.pipeline import Mapping

SITE_NAMES = ("St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic")


def raw_site(name):
    site = next(s for s in pfas.build().sites if s.name == name)
    rows = [["" if v is None else str(v) for v in r[1:]] for r in site.rows]
    return _clean_identifier(site.patient_col), [_clean_identifier(c) for c in site.columns], rows


def expected(name):
    patient_col, header, rows = raw_site(name)
    maps = [Mapping(c, s.concept, headers.unit_for(c, s.concept)) for c, s in headers.suggest_columns(header).items()]
    analysis = pipeline.analyse(header, rows, maps)
    out = pipeline.apply(analysis, maps, {g.key: "missing" for g in analysis.groups.values()}, patient_col)
    return out.header, [["" if v is None else v for v in r] for r in out.rows], out.dictionary


class FakeStore:
    DatasetProblem = auto.store.DatasetProblem

    def __init__(self, name):
        self.patient_col, self.header, self.rows = raw_site(name)
        self.saved, self.units, self.outcome, self.locked = None, None, None, False

    def tables_ready(self, cur): return True
    def own_dataset(self, cur, did, user): return {"id": did, "main_table": "m", "description": "", "origin": ""}
    def version_row(self, cur, did): return None
    def lock_dataset(self, cur, did): self.locked = True

    def read_dataset(self, cur, source, user):
        return self.patient_col, list(self.header), ["h"] * len(self.rows), [list(r) for r in self.rows]

    def save_mappings(self, cur, did, user, mappings): self.saved = mappings
    def save_units(self, cur, did, user, units): self.units = units

    def create_version(self, cur, **kw):
        self.outcome = kw["outcome"]
        return type("Made", (), {"dataset_id": 77})()
