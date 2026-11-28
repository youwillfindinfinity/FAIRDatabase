"""Shared data for the federated-learning tests: the four PFAS sites as Act 2 leaves them (standardised, impossible values
set to missing), with the data dictionary each standardisation writes. Constants live here, not in ``conftest``."""
import datetime
import uuid

from plugins.pipeline_demo.datasets import pfas
from src.dashboard.helpers import _clean_identifier
from src.standardise import headers, pipeline
from src.standardise.pipeline import Mapping

USER = str(uuid.uuid4())
SITES = ("St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic", "Northgate Hospital")
TARGET = "infant_shannon_12m"
TODAY = datetime.date(2026, 11, 27)
_cache = {}


def standardised(site_name):
    """``(header, rows, dictionary)`` of one PFAS site after the standardisation of Act 2; rows are lists of text, "" for missing."""
    if site_name not in _cache:
        site = next(s for s in pfas.build().sites if s.name == site_name)
        header = [_clean_identifier(c) for c in site.columns]
        rows = [list(r[1:]) for r in site.rows]
        maps = [Mapping(c, s.concept, s.unit) for c, s in headers.suggest_columns(header).items()]
        analysis = pipeline.analyse(header, rows, maps)
        out = pipeline.apply(analysis, maps, {g.key: "missing" for g in analysis.groups.values()}, site.patient_col)
        _cache[site_name] = (out.header, [["" if v is None else v for v in r] for r in out.rows], out.dictionary)
    return _cache[site_name]


def profile_of(site_name):
    from src.fl import contract as fc
    header, rows, dictionary = standardised(site_name)
    miss = {c: sum(1 for r in rows if r[i] == "") for i, c in enumerate(header)}
    return fc.profile(dictionary, set(header), miss, len(rows))


def site_dicts(names=SITES[:3]):
    """Resolved-site dicts as ``kernel.fl.resolve`` returns them (rows copied: a test may change them)."""
    out = []
    for i, n in enumerate(names):
        h, rows, d = standardised(n)
        out.append({"dataset_id": 100 + i, "std_id": 10 + i, "kind": "standardised", "label": n, "header": h,
                    "rows": [list(r) for r in rows], "dictionary": d})
    return out


def prepared(names=SITES[:3], target=TARGET):
    """``(contract, sites)`` the way the page builds them: the rows are split first and the shared statistics use the TRAINING rows."""
    from src.fl import contract as fc
    return fc.build_from_sites(site_dicts(names), target, today=TODAY)


def contract_for(names=SITES[:3], target=TARGET):
    return prepared(names, target)[0]


def encoded(names=SITES[:3], target=TARGET):
    """``(contract, [training.SiteData])``: train rows to train on, held-out rows to score."""
    from plugins.horizontal_fl.training import SiteData
    from src.fl import contract as fc
    contract, sites = prepared(names, target)
    data = []
    for s in sites:
        X, y, _ = fc.encode_site(contract, s["header"], s["train"])
        Xt, yt, _ = fc.encode_site(contract, s["header"], s["test"])
        data.append(SiteData(s["label"], X, y, Xt, yt))
    return contract, data
