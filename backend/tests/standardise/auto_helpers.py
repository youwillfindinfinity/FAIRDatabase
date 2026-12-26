"""The PFAS sites as uploaded (stored column names), and what the pages' default choices make of them."""
from plugins.pipeline_demo.datasets import pfas
from src.dashboard.helpers import _clean_identifier
from src.standardise import headers, pipeline
from src.standardise.pipeline import Mapping

SITE_NAMES = ("St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic")


def raw_site(name):
    site = next(s for s in pfas.build().sites if s.name == name)
    rows = [["" if v is None else str(v) for v in r[1:]] for r in site.rows]
    return _clean_identifier(site.patient_col), [_clean_identifier(c) for c in site.columns], rows


def expected(name):
    patient_col, header, rows = raw_site(name)
    maps = [Mapping(c, s.concept, s.unit) for c, s in headers.suggest_columns(header).items()]
    analysis = pipeline.analyse(header, rows, maps)
    out = pipeline.apply(analysis, maps, {g.key: "missing" for g in analysis.groups.values()}, patient_col)
    return out.header, [["" if v is None else v for v in r] for r in out.rows], out.dictionary
