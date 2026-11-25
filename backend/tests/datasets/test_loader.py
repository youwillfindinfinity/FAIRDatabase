"""create_owned_dataset: names, chunking, refusal, event. No database: stub cursor + stubbed helpers."""
import pytest

from kernel import trace
from src.dashboard import helpers
from src.datasets import loader, names


class Cur:
    """Answers the three plain-SQL queries the loader makes."""

    def __init__(self, physical=(), metadata=()):
        self.physical, self.metadata = set(physical), set(metadata)
        self.last, self.next_id = None, 100
        self.inserted = []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT to_regclass"):
            name = params[0].split('"')[1]
            self.last = [(f"_fd.{name}" if name in self.physical else None,)]
        elif s.startswith("SELECT table_name FROM _fd.metadata_tables WHERE table_name = ANY"):
            cands = set(params[0])
            self.last = [(n,) for n in self.metadata if n in cands]
        elif s.startswith("SELECT id FROM _fd.metadata_tables WHERE table_name"):
            self.next_id += 1
            self.last = [(self.next_id,)]
        else:
            raise AssertionError("unexpected query: " + s)

    def fetchone(self):
        return self.last[0] if self.last else None

    def fetchall(self):
        return list(self.last)


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setattr(helpers, "pg_ensure_schema_and_metadata", lambda cur, schema: log.append(("ensure",)))
    monkeypatch.setattr(helpers, "pg_create_data_table",
                        lambda cur, schema, table, cols, pcol: log.append(("create", table, tuple(cols), pcol)))
    monkeypatch.setattr(helpers, "pg_insert_metadata",
                        lambda cur, schema, table, main, desc, origin, owner_id=None:
                        log.append(("meta", table, main, owner_id)))
    monkeypatch.setattr(helpers, "pg_insert_data_rows",
                        lambda cur, schema, table, pcol, rows, cols, idx, hash_ids=True:
                        (log.append(("rows", table, len(rows), idx)), log.append(("hash_ids", hash_ids))))
    return log


def test_creates_one_chunk_table_with_owner(calls):
    out = loader.create_owned_dataset(
        Cur(), owner_id="u1", name="My Study!", columns=["a", "b"],
        rows=[["p1", "1", "2"], ["p2", "3", "4"]], patient_col="pid", description="d", origin="o")
    assert out.table_name.startswith("my_study_") and len(out.table_name) == len("my_study_") + 8
    assert out.chunk_tables == [out.table_name + "_p1"]
    assert out.dataset_id == 101
    assert ("meta", out.table_name + "_p1", out.table_name, "u1") in calls
    assert ("rows", out.table_name + "_p1", 2, 0) in calls


def test_wide_table_is_chunked_at_1200_columns(calls):
    cols = [f"g{i}" for i in range(1500)]
    out = loader.create_owned_dataset(
        Cur(), owner_id="u1", name="wide", columns=cols,
        rows=[["p1"] + ["1"] * 1500], patient_col="pid", description="", origin="")
    assert out.chunk_tables == [out.table_name + "_p1", out.table_name + "_p2"]
    created = [c for c in calls if c[0] == "create"]
    assert [len(c[2]) for c in created] == [1200, 300]
    assert [c[3] for c in calls if c[0] == "rows"] == [0, 1]


def test_refuses_a_name_in_use_and_retries(calls, monkeypatch):
    tries = []
    hexes = iter(["aaaaaaaa", "bbbbbbbb", "cccccccc"])
    monkeypatch.setattr(loader.secrets, "token_hex", lambda n: next(hexes))
    cur = Cur(physical={"x_aaaaaaaa_p1"}, metadata={"x_bbbbbbbb_p1"})
    out = loader.create_owned_dataset(cur, owner_id="u", name="x", columns=["a"],
                                      rows=[["p", "1"]], patient_col="pid", description="", origin="")
    assert out.table_name == "x_cccccccc"


def test_gives_up_after_three_collisions(calls, monkeypatch):
    monkeypatch.setattr(loader.secrets, "token_hex", lambda n: "deadbeef")
    cur = Cur(physical={"x_deadbeef_p1"})
    with pytest.raises(loader.DatasetNameError):
        loader.create_owned_dataset(cur, owner_id="u", name="x", columns=["a"],
                                    rows=[["p", "1"]], patient_col="pid", description="", origin="")
    assert not [c for c in calls if c[0] == "create"]


@pytest.mark.parametrize("columns,patient,rows", [
    (["a", "a"], "pid", [["p", "1", "2"]]),          # duplicate
    (["a-b", "ab"], "pid", [["p", "1", "2"]]),       # duplicate after cleaning
    (["rowid"], "pid", [["p", "1"]]),                # reserved
    (["pid"], "pid", [["p", "1"]]),                  # same as the patient column
    (["!!!"], "pid", [["p", "1"]]),                  # empty after cleaning
    (["a"], "pid", [["p", "1", "extra"]]),           # ragged row
    (["a"], "pid", []),                              # no rows
])
def test_bad_input_is_refused_before_any_table_exists(calls, columns, patient, rows):
    with pytest.raises(ValueError):
        loader.create_owned_dataset(Cur(), owner_id="u", name="x", columns=columns,
                                    rows=rows, patient_col=patient, description="", origin="")
    assert not [c for c in calls if c[0] == "create"]


def test_emits_dataset_loaded(calls):
    seen = []
    trace.add_listener(seen.append)
    try:
        loader.create_owned_dataset(Cur(), owner_id="u", name="x", columns=["a", "b"],
                                    rows=[["p", "1", "2"]], patient_col="pid", description="", origin="")
    finally:
        trace.remove_listener(seen.append)
    assert seen[0].event == "intake.dataset_loaded"
    assert seen[0].technical == {"dataset_id": 101, "rows": 1, "columns": 3}
    assert seen[0].pillar == "intake"


def test_announce_false_emits_nothing(calls):
    seen = []
    trace.add_listener(seen.append)
    try:
        made = loader.create_owned_dataset(Cur(), owner_id="u", name="x", columns=["a", "b"],
                                           rows=[["p", "1", "2"]], patient_col="pid", description="", origin="",
                                           announce=False)
    finally:
        trace.remove_listener(seen.append)
    assert seen == [] and made.dataset_id == 101


def test_hash_ids_false_is_passed_to_the_row_insert(calls):
    loader.create_owned_dataset(Cur(), owner_id="u", name="x", columns=["a"], rows=[["p", "1"]],
                                patient_col="pid", announce=False, hash_ids=False)
    assert ("hash_ids", False) in calls
    calls.clear()
    loader.create_owned_dataset(Cur(), owner_id="u", name="x", columns=["a"], rows=[["p", "1"]], patient_col="pid")
    assert ("hash_ids", True) in calls


def test_the_row_insert_keeps_the_patient_key_only_when_told_not_to_hash():
    from hashlib import sha256

    class Recorder:
        def __init__(self): self.params = []
        def execute(self, query, params=()): self.params.append(list(params))

    for hash_ids, expected in ((True, sha256(b"abc").hexdigest()), (False, "abc")):
        cur = Recorder()
        helpers.pg_insert_data_rows(cur, "fd", "t_p1", "pid", [["abc", "1"]], ["a"], 0, hash_ids=hash_ids)
        assert cur.params == [[expected, "1"]]


def test_names_helpers():
    assert names.slugify("  Three Rivers: PFAS / St. Elara ") == "three_rivers_pfas_st_elara"
    assert names.slugify("!!!") == "dataset"
    assert len(names.slugify("x" * 100)) == 40
    assert names.chunk_table_names("t", 2) == ["t_p1", "t_p2"]
