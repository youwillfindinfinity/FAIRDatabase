"""store.py against a stub cursor (no database): the SQL it sends and how it reads the answers."""
import json

import pytest

from src.datasets.loader import CreatedDataset
from src.standardise import store
from src.standardise.pipeline import Mapping, Outcome


class Cur:
    """Answers by the start of the SQL text; remembers every statement."""

    def __init__(self, answers=None, missing=()):
        self.answers, self.missing, self.sql, self.params, self.rows = answers or {}, set(missing), [], [], []

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        if text.startswith("SELECT CASE WHEN to_regclass"):
            self.rows = [(params[0] not in self.missing,)]
            return
        for prefix, rows in self.answers.items():
            if text.startswith(prefix):
                self.rows = rows
                return
        self.rows = []

    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return list(self.rows)


def test_tables_ready_needs_all_three_tables():
    assert store.tables_ready(Cur()) is True
    for name in store.TABLES:
        assert store.tables_ready(Cur(missing=[name])) is False


def test_tables_ready_asks_for_select_and_insert_rights_not_only_existence():
    cur = Cur()
    store.tables_ready(cur)
    for sql in cur.sql:
        assert "to_regclass" in sql
        # one call per right, joined with AND: a list such as 'SELECT,INSERT' is true when ANY of them is held
        for right in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            assert f"has_table_privilege(to_regclass(%s), '{right}')" in sql
        assert sql.count(" AND ") == 3 and "'SELECT,INSERT'" not in sql


def test_own_dataset_filters_by_owner():
    cur = Cur({"SELECT id, table_name, main_table": [(7, "t_p1", "t", None, "o")]})
    assert store.own_dataset(cur, 7, "u1") == {"id": 7, "table_name": "t_p1", "main_table": "t",
                                               "description": "", "origin": "o"}
    assert "owner_id = %s" in cur.sql[-1] and cur.params[-1] == ("u1", 7, "u1")
    # any chunk id of the dataset gives the first chunk: one dataset, one id
    assert "ORDER BY id LIMIT 1" in cur.sql[-1] and "main_table = (SELECT main_table" in cur.sql[-1]
    assert store.own_dataset(Cur(), 7, "u1") is None


def columns(*names):
    return {"SELECT table_name FROM _fd.metadata_tables": [("t_p1",)],
            "SELECT column_name": [(n,) for n in names]}


def test_read_dataset_splits_the_patient_key_from_the_values_and_turns_null_into_blank():
    answers = columns("pid", "a", "b")
    answers['SELECT "pid", "a", "b" FROM _fd."t_p1" ORDER BY rowid'] = [("h1", "1", None), ("h2", "2", "x")]
    cur = Cur(answers)
    pid, header, patients, rows = store.read_dataset(cur, {"main_table": "t"}, "u1")
    assert (pid, header, patients, rows) == ("pid", ["a", "b"], ["h1", "h2"], [["1", ""], ["2", "x"]])
    assert cur.params[0] == ("t", "u1")


def test_read_header_reads_no_rows():
    cur = Cur(columns("pid", "a"))
    assert store.read_header(cur, {"main_table": "t"}, "u1") == ("pid", ["a"])
    assert not any("rowid LIMIT" in s for s in cur.sql)


def test_a_dataset_in_several_tables_is_refused_plainly():
    cur = Cur({"SELECT table_name FROM _fd.metadata_tables": [("t_p1",), ("t_p2",)]})
    with pytest.raises(store.DatasetProblem, match="1,200 columns"):
        store.read_dataset(cur, {"main_table": "t"}, "u1")


def test_too_many_rows_are_refused_plainly():
    answers = columns("pid", "a")
    answers['SELECT "pid", "a" FROM _fd."t_p1" ORDER BY rowid'] = [("h", "1")] * 3
    with pytest.raises(store.DatasetProblem, match="rows"):
        store.read_dataset(Cur(answers), {"main_table": "t"}, "u1", max_rows=2)


def test_too_many_cells_are_refused_plainly_before_the_rows_are_all_read():
    answers = columns("pid", "a", "b")
    answers['SELECT "pid", "a", "b" FROM _fd."t_p1" ORDER BY rowid'] = [("h", "1", "2")] * 3
    cur = Cur(answers)
    with pytest.raises(store.DatasetProblem, match="cells"):
        store.read_dataset(cur, {"main_table": "t"}, "u1", max_rows=100, max_cells=6)    # 3 columns: 2 rows allowed
    assert cur.sql[-1].endswith("LIMIT 3")


def test_an_unsafe_column_name_is_refused():
    answers = columns("pid", 'a"; DROP TABLE x; --')
    with pytest.raises(store.DatasetProblem):
        store.read_dataset(Cur(answers), {"main_table": "t"}, "u1")


def test_save_mappings_replaces_the_old_rows():
    cur = Cur()
    store.save_mappings(cur, 7, "u1", [Mapping("a", "pfoa", "ng/mL"),
                                       Mapping("b", "custom", None, "CHEBI:1", "x", "ols", True)])
    assert cur.sql[0].startswith("DELETE FROM _fd.std_mappings") and cur.params[0] == (7, "u1")
    assert [p[1] for p in cur.params[1:]] == ["a", "b"]
    assert cur.params[2][3:8] == ("CHEBI:1", "x", None, "ols", True) and cur.params[1][7] is False


def test_load_mappings_rebuilds_mapping_objects():
    cur = Cur({"SELECT column_name, concept_key": [("a", "pfoa", "ng/mL", None, None, "dictionary", False),
                                                    ("b", "custom", None, "CHEBI:1", "x", "ols", True)]})
    assert store.load_mappings(cur, 7) == [Mapping("a", "pfoa", "ng/mL", None, None, "dictionary", False),
                                           Mapping("b", "custom", None, "CHEBI:1", "x", "ols", True)]


def test_save_units_updates_only_the_owners_rows():
    cur = Cur()
    store.save_units(cur, 7, "u1", {"a": "nmol/L"})
    assert cur.params[0] == ("nmol/L", 7, "a", "u1") and "owner_id = %s" in cur.sql[0]


def run_create_version(monkeypatch, demo):
    seen = {}

    def fake_create(cur, **kw):
        seen.update(kw)
        return CreatedDataset(dataset_id=99, table_name="t_std_ab12", chunk_tables=["t_std_ab12_p1"])

    monkeypatch.setattr(store.loader, "create_owned_dataset", fake_create)
    monkeypatch.setattr(store.hidden, "hidden_from_strangers", lambda cur, tables: demo)
    outcome = Outcome(header=["pfoa"], rows=[["1"], [None]], kept=[0, 2], report={"rows_out": 2},
                      dictionary=[{"column": "pfoa"}], converted_values=0, rescaled_values=0, resolved=0)
    cur = Cur({"SELECT table_name FROM _fd.metadata_tables": [("t_p1",)]})
    made = store.create_version(cur, owner_id="u1", source={"id": 7, "main_table": "t", "description": "Demo"},
                                patient_col="pid", patients=["h0", "h1", "h2"], outcome=outcome)
    return seen, cur, made


def test_create_version_writes_a_new_dataset_links_it_and_stores_report_and_dictionary(monkeypatch):
    seen, cur, made = run_create_version(monkeypatch, demo=True)
    assert made.dataset_id == 99
    assert seen["rows"] == [["h0", "1"], ["h2", None]]            # the original keys, NULL for set-missing
    assert seen["hash_ids"] is False and seen["announce"] is False and seen["patient_col"] == "pid"
    assert seen["owner_id"] == "u1" and seen["description"].startswith("Standardised version. Demo")
    link = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.dataset_versions"))
    assert link == (99, 7, "u1", True)
    rep = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.std_reports"))
    assert json.loads(rep[3]) == {"rows_out": 2} and json.loads(rep[4]) == [{"column": "pfoa"}]
    assert not any(s.startswith(("UPDATE", "DELETE")) for s in cur.sql)           # the original is untouched


def test_a_copy_fails_closed_when_the_demo_data_check_cannot_be_made(monkeypatch):
    def broken(cur, tables):
        raise store.hidden.HiddenLookupError("provider failed")

    seen = {}
    monkeypatch.setattr(store.loader, "create_owned_dataset",
                        lambda cur, **kw: CreatedDataset(dataset_id=99, table_name="t_std", chunk_tables=["t_std_p1"]))
    monkeypatch.setattr(store.hidden, "hidden_from_strangers", broken)
    outcome = Outcome(header=["pfoa"], rows=[["1"]], kept=[0], report={}, dictionary=[], converted_values=0,
                      rescaled_values=0, resolved=0)
    cur = Cur({"SELECT table_name FROM _fd.metadata_tables": [("t_p1",)]})
    store.create_version(cur, owner_id="u1", source={"id": 7, "main_table": "t", "description": ""},
                         patient_col="pid", patients=["h"], outcome=outcome)
    link = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.dataset_versions"))
    assert link[3] is True                      # hidden, the safe default


def test_a_copy_of_ordinary_data_is_not_flagged_demo_hidden(monkeypatch):
    _, cur, _ = run_create_version(monkeypatch, demo=False)
    link = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.dataset_versions"))
    assert link[3] is False


def test_load_report_accepts_json_text_or_parsed_json():
    parsed = Cur({"SELECT source_dataset_id, report": [(7, {"a": 1}, [{"c": 1}])]})
    assert store.load_report(parsed, 99, "u1") == (7, {"a": 1}, [{"c": 1}])
    text = Cur({"SELECT source_dataset_id, report": [(7, '{"a": 1}', '[{"c": 1}]')]})
    assert store.load_report(text, 99, "u1") == (7, {"a": 1}, [{"c": 1}])
    assert store.load_report(Cur(), 99, "u1") is None
    assert "owner_id = %s" in parsed.sql[0]


def test_list_datasets_counts_only_standardised_versions():
    cur = Cur({"SELECT DISTINCT ON": [(1, "orig", "d")], "SELECT source_dataset_id, max": [(1, 2, 1)]})
    store.list_datasets(cur, "u1")
    counted = next(s for s in cur.sql if s.startswith("SELECT source_dataset_id, max"))
    assert "kind = 'standardised'" in counted


def test_lock_dataset_takes_a_transaction_advisory_lock_per_dataset():
    cur = Cur()
    store.lock_dataset(cur, 7)
    assert cur.sql == ["SELECT pg_advisory_xact_lock(hashtext(%s))"] and cur.params == [("std:7",)]


def test_list_datasets_marks_versions():
    cur = Cur({"SELECT DISTINCT ON": [(1, "orig", "d"), (2, "orig_std", "")],
               "SELECT source_dataset_id, max": [(1, 2, 1)], "SELECT dataset_id FROM _fd.dataset_versions": [(2,)]})
    rows = store.list_datasets(cur, "u1")
    assert rows[0]["version_id"] == 2 and rows[0]["is_version"] is False
    assert rows[1]["is_version"] is True
