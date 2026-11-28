"""Reading the sites: owner scoping, the standardisation tip, protected versions, simulated sites (stub cursor, no database)."""
import pytest

from fl_helpers import SITES, TARGET, TODAY, standardised
from src.fl import sites as fs
from src.standardise import store as std_store


class Env:
    """A tiny in-memory catalogue: originals 1..3, their standardised copies 11..13, and 21 a protected copy of 13."""

    def __init__(self):
        self.originals = {1: SITES[0], 2: SITES[1], 3: SITES[2]}
        self.std = {11: 1, 12: 2, 13: 3}
        self.protected = {21: 13}
        self.reports = {11: SITES[0], 12: SITES[1], 13: SITES[2]}

    def install(self, monkeypatch, owner="u1"):
        monkeypatch.setattr(std_store, "tables_ready", lambda cur: True)

        def own(cur, ds, user):
            known = set(self.originals) | set(self.std) | set(self.protected)
            return {"id": ds, "table_name": f"t{ds}_p1", "main_table": f"t{ds}", "description": "", "origin": ""} if ds in known and user == owner else None
        monkeypatch.setattr(std_store, "own_dataset", own)
        monkeypatch.setattr(std_store, "version_row", lambda cur, ds: (self.std[ds], "standardised") if ds in self.std
                            else ((self.protected[ds], "protected") if ds in self.protected else None))
        monkeypatch.setattr(std_store, "latest_version", lambda cur, src: next((s for s, o in self.std.items() if o == src), None))
        monkeypatch.setattr(std_store, "load_report", lambda cur, ds, user: None if ds not in self.reports else (0, {}, standardised(self.reports[ds])[2]))

        def read(cur, source, user, max_rows=0):
            name = self.reports.get(source["id"]) or self.reports[self.protected[source["id"]]]
            h, rows, _ = standardised(name)
            return "pat_no", h, ["k"] * len(rows), rows
        monkeypatch.setattr(std_store, "read_dataset", read)


class Cur:
    def __init__(self, protected=None, table=True):
        self.protected, self.table, self.row = protected, table, None

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT to_regclass"):
            self.row = ("_fd.gdpr_protections",) if self.table else (None,)
        elif s.startswith("SELECT max(protected_dataset_id)"):
            self.row = (self.protected.get(params[0]) if self.protected else None,)

    def fetchone(self): return self.row


@pytest.fixture
def env(monkeypatch):
    e = Env()
    e.install(monkeypatch)
    return e


def test_an_original_is_read_through_its_standardised_copy_and_a_protected_copy_wins_when_there_is_one(env):
    got = fs.resolve(Cur(), 1, "u1")
    assert got["dataset_id"] == 11 and got["kind"] == "standardised"
    got = fs.resolve(Cur(protected={13: 21}), 13, "u1")
    assert (got["dataset_id"], got["std_id"], got["kind"]) == (21, 13, "protected")
    assert fs.resolve(Cur(), 21, "u1")["std_id"] == 13                        # asked for the protected copy itself
    assert fs.resolve(Cur(table=False), 13, "u1")["kind"] == "standardised"   # no GDPR tables: no protected copies


def test_a_dataset_that_was_never_standardised_stops_with_the_tip_and_the_id_to_standardise(env):
    env.std = {11: 1, 13: 3}
    with pytest.raises(fs.NotStandardised) as e:
        fs.resolve(Cur(), 2, "u1")                                            # 2 has no standardised copy
    assert e.value.dataset_id == 2 and "Standardise" in str(e.value) and "columns" in str(e.value)
    env.std[12] = 2                                                           # a copy with no data dictionary
    env.reports.pop(12, None)
    with pytest.raises(fs.NotStandardised):
        fs.resolve(Cur(), 12, "u1")


def test_another_users_dataset_is_not_found_and_the_sentence_holds_no_value(env):
    with pytest.raises(fs.SiteProblem, match="not found") as e:
        fs.resolve(Cur(), 1, "someone-else")
    assert not any(ch.isdigit() for ch in str(e.value))


def test_prepare_builds_the_contract_from_three_sites_and_refuses_two_versions_of_the_same_data(env):
    contract, sites = fs.prepare(Cur(), [1, 12, 13], "u1", TARGET, today=TODAY)
    assert [s["dataset_id"] for s in sites] == [11, 12, 13] and contract["input_dim"] == 7
    assert [s["label"] for s in contract["sites"]] == ["t11", "t12", "t13"]
    with pytest.raises(fs.SiteProblem, match="versions of the same data"):
        fs.prepare(Cur(), [1, 11], "u1", TARGET, today=TODAY)
    with pytest.raises(fs.SiteProblem, match="at least one"):
        fs.prepare(Cur(), [], "u1", TARGET)
    with pytest.raises(fs.SiteProblem, match="at most"):
        fs.prepare(Cur(), list(range(100, 120)), "u1", TARGET)


def test_the_targets_on_offer_are_the_concepts_every_site_has(env):
    sites = [fs.resolve(Cur(), i, "u1") for i in (1, 12, 13)]
    assert fs.target_choices(sites) == ["bmi", "infant_shannon_12m", "pfoa", "pfos"]
    sites[0]["dictionary"] = [e for e in sites[0]["dictionary"] if e["concept"] != "bmi"]
    assert "bmi" not in fs.target_choices(sites)


def site():
    h, rows, d = standardised("Harbourview Clinic")
    return {"dataset_id": 13, "std_id": 13, "kind": "standardised", "label": "t13", "header": h, "rows": [list(r) for r in rows], "dictionary": d}


def test_a_random_split_keeps_every_row_once_is_fixed_and_labels_carry_no_value():
    parts = fs.partition(site(), n_sites=4)
    assert [len(p["rows"]) for p in parts] == [100] * 4 and [p["label"] for p in parts] == [f"part {i}" for i in range(1, 5)]
    assert sorted(map(tuple, (r for p in parts for r in p["rows"]))) == sorted(map(tuple, site()["rows"]))
    assert [p["rows"][0] for p in parts] == [p["rows"][0] for p in fs.partition(site(), n_sites=4)]


def test_a_split_by_a_column_gives_one_site_per_value_and_refuses_tiny_or_too_many_sites():
    s = site()
    j = s["header"].index("postcode")
    for i, r in enumerate(s["rows"]):                      # three groups of unequal size
        r[j] = "A" if i < 200 else ("B" if i < 350 else "C")
    parts = fs.partition(s, site_column="postcode")
    assert [len(p["rows"]) for p in parts] == [200, 150, 50] and all("A" not in p["label"] for p in parts)
    with pytest.raises(fs.SiteProblem, match="at least 500"):
        fs.partition(s, n_sites=4, min_rows=500)
    for bad in (1, 11, 0):
        with pytest.raises(fs.SiteProblem, match="between 2 and 10"):
            fs.partition(site(), n_sites=bad)
    with pytest.raises(fs.SiteProblem, match="not in the dataset"):
        fs.partition(site(), site_column="no_such")


def test_the_contract_of_a_split_dataset_is_built_from_its_parts():
    contract, parts = fs.build_from_sites(fs.partition(site(), n_sites=3), TARGET, today=TODAY)
    assert [s["status"] for s in contract["sites"]] == ["ok"] * 3 and contract["input_dim"] == 7


def test_the_kernel_facade_exposes_what_the_plugin_needs():
    from kernel import fl as kfl
    assert {"prepare", "encode_site", "problems", "charge_round", "NotStandardised", "STANDARDISE_TIP", "partition",
            "build_from_sites", "list_datasets", "resolve", "target_choices"} <= set(kfl.__all__)


def test_locate_finds_the_table_and_the_dictionary_without_reading_a_row(env, monkeypatch):
    monkeypatch.setattr(std_store, "read_dataset", lambda *a, **k: pytest.fail("no rows may be read"))
    got = fs.locate(Cur(protected={13: 21}), 13, "u1")
    assert (got["dataset_id"], got["std_id"], got["kind"], got["label"]) == (21, 13, "protected", "t21") and got["dictionary"]


def test_the_page_lists_one_entry_per_dataset_lineage_with_what_would_be_read(env, monkeypatch):
    monkeypatch.setattr(std_store, "list_datasets", lambda cur, owner: [
        {"id": 1, "main_table": "a", "version_id": 11, "is_version": False},          # standardised, with a protected copy
        {"id": 2, "main_table": "b", "version_id": 12, "is_version": False},          # standardised only
        {"id": 3, "main_table": "c", "version_id": None, "is_version": False},        # never standardised
        {"id": 11, "main_table": "a_std", "version_id": None, "is_version": True},    # the copies are not listed again
        {"id": 21, "main_table": "a_prot", "version_id": None, "is_version": True}])
    got = fs.lineages(Cur(protected={11: 21}), "u1")
    assert got == [{"id": 1, "name": "a", "reads": "protected", "ready": True}, {"id": 2, "name": "b", "reads": "standardised", "ready": True},
                   {"id": 3, "name": "c", "reads": "original", "ready": False}]


def test_the_held_out_rows_are_split_off_before_the_statistics_and_every_site_keeps_its_own_split(env):
    contract, sites = fs.prepare(Cur(), [1, 12, 13], "u1", TARGET, today=TODAY)
    assert [(len(s["train"]), len(s["test"])) for s in sites] == [(320, 80)] * 3
    assert sites[0]["test"] != sites[1]["test"]                       # a different permutation per site
