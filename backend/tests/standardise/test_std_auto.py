"""``kernel.standardise.standardise_defaults``: the choices the demo makes for a prepared track, on the real PFAS data
(the store is replaced by an in-memory one; the pipeline is the real one)."""
import pytest

from auto_helpers import SITE_NAMES, expected, raw_site
from kernel import standardise as ks, trace
from plugins.pipeline_demo.catalogue import check_technical
from src.standardise import auto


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


@pytest.fixture
def events():
    got = []
    trace.add_listener(got.append)
    yield got
    trace.remove_listener(got.append)


@pytest.mark.parametrize("name", SITE_NAMES)
def test_defaults_give_the_standardised_data_of_the_pages(monkeypatch, events, name):
    store = FakeStore(name)
    monkeypatch.setattr(auto, "store", store)
    assert ks.standardise_defaults(None, "u", 5) == 77
    header, rows, dictionary = expected(name)
    assert store.locked and store.saved
    assert store.outcome.header == header
    assert [["" if v is None else v for v in r] for r in store.outcome.rows] == rows
    assert store.outcome.dictionary == dictionary
    mine = [e for e in events if e.event.startswith("standardise.")]
    assert [e.event for e in mine][0] == "standardise.mapping_saved"
    assert [e.event for e in mine][-1] == "standardise.dataset_created"
    assert "standardise.units_harmonised" in [e.event for e in mine]
    for e in mine:
        assert e.technical["prepared"] is True, e.event
        assert check_technical(e.event, e.technical) == [] or e.event == "standardise.dataset_created", e.event


def test_the_defaults_set_problem_values_to_missing(monkeypatch, events):
    seen = {}
    real = auto.pipeline.apply

    def apply(analysis, mappings, decisions, **kw):
        seen.update(decisions)
        return real(analysis, mappings, decisions, **kw)
    monkeypatch.setattr(auto, "store", FakeStore(SITE_NAMES[0]))
    monkeypatch.setattr(auto.pipeline, "apply", apply)
    ks.standardise_defaults(None, "u", 5)
    assert seen and set(seen.values()) == {"missing"}


def test_a_dataset_that_is_not_the_users_is_refused(monkeypatch):
    store = FakeStore(SITE_NAMES[0])
    store.own_dataset = lambda *a: None
    monkeypatch.setattr(auto, "store", store)
    with pytest.raises(auto.store.DatasetProblem):
        ks.standardise_defaults(None, "u", 5)
    assert store.saved is None
