"""gdpr_store.py against a stub cursor (no database): owner scoping, per-right checks, the budget, erasure."""
import json
import re

import pytest

from src.datasets.loader import CreatedDataset
from src.privacy import gdpr_store as store, risk
from src.standardise import store as std_store

from gdpr_helpers import BudgetCur


class Cur:
    def __init__(self, answers=None, rights=None, missing=(), counts=None, audit=True, audit_rights=None):
        self.answers, self.missing, self.counts, self.audit = answers or {}, set(missing), counts or {}, audit
        self.rights = rights if rights is not None else {"SELECT", "INSERT", "UPDATE", "DELETE"}
        self.audit_rights = audit_rights if audit_rights is not None else {"SELECT", "INSERT", "DELETE"}
        self.sql, self.params, self.rows = [], [], []

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        if text.startswith("SELECT CASE WHEN to_regclass"):
            wanted = re.findall(r"has_table_privilege\(to_regclass\(%s\), '(\w+)'\)", text)
            if params[0] == "_fd.plugin_audit":
                self.rows = [(self.audit and params[0] not in self.missing and set(wanted) <= self.audit_rights,)]
            else:
                self.rows = [(params[0] not in self.missing and set(wanted) <= self.rights,)]
            assert len(wanted) == len(set(wanted)) == len(params) - 1, "one right per check, one table name per check"
        elif text.startswith("SELECT to_regclass"):
            name = text.split("'")[1] if "'" in text else params[0]
            self.rows = [(None,)] if (name in self.missing or (name == "_fd.plugin_audit" and not self.audit)) else [(name,)]
        elif text.startswith("SELECT count(*)"):
            table = re.search(r"FROM (_fd\.\w+)", text).group(1)
            self.rows = [(self.counts.get(table, 0),)]
        else:
            self.rows = next((r for p, r in self.answers.items() if text.startswith(p)), [])

    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return list(self.rows)


@pytest.fixture(autouse=True)
def _std_ready(monkeypatch):
    monkeypatch.setattr(std_store, "tables_ready", lambda cur: True)


def test_tables_ready_needs_every_right_on_each_table_each_checked_on_its_own_and_the_standardisation_tables(monkeypatch):
    assert store.tables_ready(Cur()) is True
    for right in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert store.tables_ready(Cur(rights={"SELECT", "INSERT", "UPDATE", "DELETE"} - {right})) is False, right
    for name in store.TABLES:
        assert store.tables_ready(Cur(missing=[name])) is False
    cur = Cur()
    store.tables_ready(cur)
    assert cur.sql[0].count(" AND ") == 3 and "'SELECT,INSERT" not in cur.sql[0] and len(cur.params[0]) == 5
    assert cur.params[-1] == ("_fd.plugin_audit",) * 4 and cur.sql[-1].count(" AND ") == 2
    monkeypatch.setattr(std_store, "tables_ready", lambda cur: False)
    assert store.tables_ready(Cur()) is False


def test_tables_ready_also_needs_the_audit_table_with_insert_select_and_delete_each_on_its_own():
    assert store.tables_ready(Cur(audit_rights={"SELECT", "INSERT", "DELETE"})) is True
    for right in ("SELECT", "INSERT", "DELETE"):
        assert store.tables_ready(Cur(audit_rights={"SELECT", "INSERT", "DELETE"} - {right})) is False, right
    assert store.tables_ready(Cur(audit=False)) is False


def test_an_assessment_is_saved_and_read_back_by_its_owner_only():
    result = risk.assess([["a"]] * 5 + [["b"]], [0], 5)
    cur = Cur()
    store.save_assessment(cur, 7, "u1", result, ["q"], ["s"], 0.5)
    p = cur.params[0]
    assert p[:2] == (7, "u1") and json.loads(p[2]) == ["q"] and json.loads(p[3]) == ["s"] and p[4:10] == (6, 2, 1, 1, 1, 5)
    assert json.loads(p[11]) == [[1, 1], [5, 5]]
    row = (["q"], '["s"]', 6, 2, 1, 1, 1, 5, 0.5, [[1, 1], [5, 5]], "t")
    got = store.last_assessment(Cur({"SELECT qi_columns": [row]}), 7, "u1")
    assert got["qi"] == ["q"] and got["sensitive"] == ["s"] and got["histogram"] == ((1, 1), (5, 5)) and got["p29"] == 0.5
    cur = Cur({"SELECT qi_columns": [row]})
    store.last_assessment(cur, 7, "u1")
    assert "owner_id = %s" in cur.sql[0] and cur.params[0] == (7, "u1")
    assert store.last_assessment(Cur(), 7, "u1") is None
    assert store.last_assessment(Cur({"SELECT qi_columns": [("x",) * 11]}), 7, "u1") is None


def test_the_protected_copy_keeps_the_keys_flags_demo_data_fail_closed_and_stores_the_plan(monkeypatch):
    seen = {}

    def fake_create(cur, **kw):
        seen.update(kw)
        return CreatedDataset(dataset_id=99, table_name="p_prot_ab", chunk_tables=["p_prot_ab_p1"])
    monkeypatch.setattr(store.loader, "create_owned_dataset", fake_create)
    monkeypatch.setattr(store.hidden, "hidden_from_strangers", lambda cur, tables: True)
    cur = Cur({"SELECT table_name FROM _fd.metadata_tables": [("t_p1",)]})
    store.create_protected(cur, owner_id="u1", source={"id": 7, "main_table": "t", "description": "Demo"}, patient_col="pid",
                           header=["a", "b"], rows=[["x", ""], ["y", "2"]], patients=["h0", "h1", "h2"],
                           keep=[True, False, True], plan=[{"column": "a"}], dropped=["n"], k_target=5, k_achieved=7,
                           classes=3, p29_before=0.0, p29_after=0.6)
    assert seen["rows"] == [["h0", "x", None], ["h2", "y", "2"]]           # original keys, NULL for a blank
    assert seen["hash_ids"] is False and seen["announce"] is False and seen["patient_col"] == "pid"
    link = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.dataset_versions"))
    assert link == (99, 7, "u1", True) and "'protected'" in next(s for s in cur.sql if s.startswith("INSERT INTO _fd.dataset_versions"))
    prot = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.gdpr_protections"))
    assert prot[:3] == (99, 7, "u1") and prot[5:10] == (5, 7, 3, 1, 3) and json.loads(prot[3]) == [{"column": "a"}]

    def lookup_fails(cur, tables):
        raise store.hidden.HiddenLookupError("x")
    monkeypatch.setattr(store.hidden, "hidden_from_strangers", lookup_fails)
    cur = Cur({"SELECT table_name FROM _fd.metadata_tables": [("t_p1",)]})
    store.create_protected(cur, owner_id="u1", source={"id": 7, "main_table": "t", "description": ""}, patient_col="pid",
                           header=["a"], rows=[["x"]], patients=["h0"], keep=[True], plan=[], dropped=[], k_target=5,
                           k_achieved=5, classes=1, p29_before=None, p29_after=None)
    assert next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO _fd.dataset_versions"))[3] is True


def test_the_protection_and_the_latest_copies_are_read_by_owner():
    row = (7, [{"column": "a"}], ["n"], 5, 6, 400, 4, 40, 0.0, 0.5, "t")
    cur = Cur({"SELECT source_dataset_id, plan": [row]})
    got = store.protection(cur, 99, "u1")
    assert got["k_achieved"] == 6 and got["dropped"] == ["n"] and cur.params[0] == (99, "u1") and "owner_id = %s" in cur.sql[0]
    assert store.protection(Cur(), 99, "u1") is None
    cur = Cur({"SELECT source_dataset_id, max": [(7, 99)]})
    assert store.latest_protections(cur, "u1", [7]) == {7: 99} and store.latest_protections(Cur(), "u1", []) == {}


def test_the_lineage_is_the_chain_to_the_root_and_all_its_descendants_for_this_owner_only():
    cur = BudgetCur({3: [3.0, 1.0], 9: [2.0, 0.5]})
    got = store.lineage_budgets(cur, 9, "u1")
    assert [b["dataset_id"] for b in got] == [3, 9] and got[0]["remaining"] == 2.0 and got[1]["remaining"] == 1.5
    sql = next(s for s in cur.sql if s.startswith("WITH RECURSIVE"))
    assert "_fd.dataset_versions" in sql and sql.count("v.owner_id = %s") == 4 - 1 and "UNION SELECT %s::bigint" in sql
    assert cur.params[-1] == (9, "u1", "u1", "u1", 9, "u1")
    assert "FROM _fd.metadata_tables m WHERE m.id = b.dataset_id AND m.owner_id = %s" in sql   # every id taken is the owner's
    assert sql.count("v.source_dataset_id IS NOT NULL") == 2          # a deleted source (NULL) is no parent: the copy is a root
    assert store.lineage_budgets(Cur(missing=["_fd.fl_epsilon_budget"]), 7, "u1") == []
    assert store.lineage_budgets(BudgetCur({}), 7, "u1") == []


def test_a_release_is_charged_to_every_enrolled_budget_in_the_lineage_or_to_none():
    cur = BudgetCur({3: [3.0, 0.0], 9: [2.0, 0.0]})
    assert store.charge_budgets(cur, 9, "u1", 1.5) == [3, 9]
    assert cur.budgets == {3: [3.0, 1.5], 9: [2.0, 1.5]}
    ups = [s for s in cur.sql if s.startswith("UPDATE")]
    assert len(ups) == 2 and all("spent + %s <= total_budget + %s" in s and "RETURNING" in s for s in ups)
    assert store.charge_budgets(cur, 9, "u1", 1.5) is None                      # 3.0 would fit the first twice, the second not
    assert store.charge_budgets(BudgetCur({}), 9, "u1", 1.0) == []              # nothing enrolled: nothing to charge, no refusal


def test_when_one_budget_in_the_lineage_does_not_fit_none_is_kept_after_the_rollback():
    budgets = {3: [10.0, 0.0], 9: [1.0, 0.5]}
    cur = BudgetCur(budgets)
    assert store.charge_budgets(cur, 9, "u1", 0.8) is None
    assert budgets == {3: [10.0, 0.0], 9: [1.0, 0.5]}   # the savepoint undoes the charge already made on budget 3
    assert any(s.startswith("SAVEPOINT gdpr_charge") for s in cur.sql) and any(s.startswith("ROLLBACK TO SAVEPOINT gdpr_charge") for s in cur.sql)


def test_ten_charges_of_a_tenth_against_one_all_succeed_and_an_eleventh_does_not():
    budgets = {7: [1.0, 0.0]}
    cur = BudgetCur(budgets)
    for _ in range(10):
        assert store.charge_budgets(cur, 7, "u1", 0.1) == [7]
    assert store.charge_budgets(cur, 7, "u1", 0.1) is None
    assert budgets[7][1] == pytest.approx(1.0)


def test_the_tolerance_is_for_rounding_only_one_and_two_tenths_fit_in_three_tenths_but_a_millionth_over_does_not():
    assert 0.1 + 0.2 > 0.3                             # the rounding the tolerance exists for
    cur = BudgetCur({7: [0.3, 0.0]})
    assert store.charge_budgets(cur, 7, "u1", 0.1) == [7] and store.charge_budgets(cur, 7, "u1", 0.2) == [7]
    assert store.charge_budgets(BudgetCur({7: [1.0, 1.0]}), 7, "u1", 1e-6) is None


def test_erase_checks_fail_loudly_when_rows_remain_and_never_block_without_rights():
    store.assert_erased(Cur(), [1, 2], 'u1')
    store.assert_erased(Cur(counts={"_fd.gdpr_noise_runs": 3}), [], 'u1')
    with pytest.raises(store.EraseIncomplete, match="gdpr_noise_runs"):
        store.assert_erased(Cur(counts={"_fd.gdpr_noise_runs": 1}), [1], 'u1')
    with pytest.raises(store.EraseIncomplete, match="gdpr_protections"):
        store.assert_erased(Cur(counts={"_fd.gdpr_protections": 1}), [1], 'u1')
    for right in ("DELETE", "SELECT"):
        cur = Cur(rights={"SELECT", "INSERT", "UPDATE", "DELETE"} - {right}, counts={"_fd.gdpr_assessments": 5})
        store.assert_erased(cur, [1], 'u1')
        store.purge_owner_rows(cur, "u1")
        store.assert_owner_clear(cur, "u1")
        assert not any(re.search(r"FROM _fd\.gdpr_", s) for s in cur.sql if s.startswith(("SELECT count", "DELETE")))


def test_the_guest_purge_deletes_child_first_and_the_owners_gdpr_audit_rows_and_checks_afterwards():
    cur = Cur()
    store.purge_owner_rows(cur, "u1")
    deletes = [s for s in cur.sql if s.startswith("DELETE")]
    assert deletes[0].startswith("DELETE FROM _fd.plugin_audit") and "resource LIKE 'gdpr" in deletes[0]
    assert [re.search(r"FROM (_fd\.\w+)", d).group(1) for d in deletes[1:]] == list(reversed(store.TABLES))
    store.assert_owner_clear(Cur(), "u1")
    with pytest.raises(store.EraseIncomplete, match="gdpr_assessments"):
        store.assert_owner_clear(Cur(counts={"_fd.gdpr_assessments": 2}), "u1")
    with pytest.raises(store.EraseIncomplete, match="audit"):
        store.assert_owner_clear(Cur(counts={"_fd.plugin_audit": 1}), "u1")
    store.purge_owner_rows(Cur(audit=False), "u1")


def test_the_audit_purge_and_check_each_need_their_own_rights_on_the_audit_table():
    # DELETE without SELECT, or SELECT without DELETE: no purge is attempted (it would fail or be refused)
    for rights in ({"DELETE"}, {"SELECT"}, set()):
        cur = Cur(audit_rights=rights)
        store.purge_owner_audit(cur, "u1")
        assert not any(s.startswith("DELETE FROM _fd.plugin_audit") for s in cur.sql), rights
    cur = Cur(audit_rights={"SELECT", "DELETE"})
    store.purge_owner_audit(cur, "u1")
    assert any(s.startswith("DELETE FROM _fd.plugin_audit") for s in cur.sql)
    for rights in ({"DELETE"}, set()):                    # cannot count without SELECT: not counted, not an error
        cur = Cur(audit_rights=rights, counts={"_fd.plugin_audit": 4})
        store.assert_owner_clear(cur, "u1")
        assert not any(s.startswith("SELECT count(*) FROM _fd.plugin_audit") for s in cur.sql), rights
    with pytest.raises(store.EraseIncomplete, match="audit"):
        store.assert_owner_clear(Cur(audit_rights={"SELECT"}, counts={"_fd.plugin_audit": 4}), "u1")


def test_reading_a_too_big_dataset_is_a_fixed_plain_problem(monkeypatch):
    def too_big(cur, source, user, max_rows=0):
        raise std_store.DatasetProblem("Datasets with more than 20,000 rows cannot be standardised yet.")
    monkeypatch.setattr(std_store, "read_dataset", too_big)
    with pytest.raises(store.GdprProblem, match="too large or too wide"):
        store.read(Cur(), {"id": 1}, "u1")


def test_the_repeat_check_takes_the_lock_and_keys_on_plan_k_and_the_sorted_sensitive_columns():
    cur = Cur({"SELECT max(protected_dataset_id)": [(99,)]})
    assert store.existing_protection(cur, 7, "u1", [{"column": "a", "level": 2}], 5, ["b", "a"]) == 99
    assert cur.sql[0].startswith("SELECT pg_advisory_xact_lock") and "sensitive_columns = %s::jsonb" in cur.sql[1]
    assert "owner_id = %s" in cur.sql[1] and json.loads(cur.params[1][-1]) == ["a", "b"] and cur.params[1][2] == 5
    assert store.existing_protection(Cur(), 7, "u1", [], 5) is None
    assert store.existing_protection(Cur({"SELECT max": [(None,)]}), 7, "u1", [], 5) is None


@pytest.mark.parametrize("amount", [-5.0, 0, 0.0, float("nan"), float("inf"), float("-inf")])
def test_an_amount_that_is_not_a_positive_finite_number_is_refused_before_any_sql(amount):
    cur = BudgetCur({7: [1.0, 0.0]})
    with pytest.raises(ValueError):
        store.charge_budgets(cur, 7, "u1", amount)
    assert cur.sql == [] and cur.budgets == {7: [1.0, 0.0]}


def test_a_refusal_leaves_no_partial_charge_whatever_the_caller_does_next():
    budgets = {3: [10.0, 1.0], 5: [10.0, 2.0], 9: [1.0, 0.9]}
    assert store.charge_budgets(BudgetCur(budgets), 9, "u1", 0.5) is None
    assert budgets == {3: [10.0, 1.0], 5: [10.0, 2.0], 9: [1.0, 0.9]}


def test_a_budget_table_with_the_wrong_column_type_fails_closed_with_a_fixed_sentence_and_logs_only_class_and_code(caplog):
    import psycopg2.errors
    err = psycopg2.errors.UndefinedFunction("operator does not exist: uuid = bigint SECRET")
    cur = BudgetCur({7: [1.0, 0.0]})
    cur.fail_lineage = err
    with pytest.raises(store.GdprProblem, match="privacy budget .* cannot be checked"):
        store.lineage_budgets(cur, 7, "u1")
    assert "UndefinedFunction" in caplog.text and "SECRET" not in caplog.text and "uuid = bigint" not in caplog.text
    with pytest.raises(store.GdprProblem):
        store.charge_budgets(cur, 7, "u1", 0.5)


def test_the_protected_copy_needs_one_output_row_per_kept_source_row_and_one_flag_per_patient(monkeypatch):
    monkeypatch.setattr(store.loader, "create_owned_dataset", lambda cur, **kw: pytest.fail("must not be reached"))
    common = dict(owner_id="u1", source={"id": 7, "main_table": "t", "description": ""}, patient_col="pid", header=["a"],
                  plan=[], dropped=[], k_target=5, k_achieved=5, classes=1, p29_before=None, p29_after=None)
    with pytest.raises(ValueError):
        store.create_protected(Cur(), rows=[["x"]], patients=["h0", "h1"], keep=[True, False, True], **common)
    with pytest.raises(ValueError):
        store.create_protected(Cur(), rows=[["x"], ["y"]], patients=["h0", "h1"], keep=[True, False], **common)


class OwnedRows(Cur):
    """Counts GDPR rows the way the database would: by dataset id and, when asked, by owner."""

    def __init__(self, rows):
        super().__init__()
        self.owned = rows                      # [(table, dataset id, owner)]

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        if text.startswith("SELECT count(*) FROM _fd.gdpr_"):
            table = re.search(r"FROM (_fd\.\w+)", text).group(1)
            ids = params[0]
            owner = params[1] if "owner_id = %s" in text else None
            self.sql.append(text); self.params.append(params)
            self.rows = [(sum(1 for t, d, o in self.owned if t == table and d in ids and (owner is None or o == owner)),)]
            return
        super().execute(sql, params)


def test_another_owners_gdpr_rows_do_not_stop_an_erase_check_but_the_owners_own_do():
    rows = [("_fd.gdpr_noise_runs", 5, "someone-else")]
    store.assert_erased(OwnedRows(rows), [5], "u1")
    with pytest.raises(store.EraseIncomplete, match="gdpr_noise_runs"):
        store.assert_erased(OwnedRows(rows + [("_fd.gdpr_noise_runs", 5, "u1")]), [5], "u1")
    cur = OwnedRows([])
    store.assert_erased(cur, [5], "u1")
    assert all("owner_id = %s" in s for s in cur.sql if s.startswith("SELECT count(*) FROM _fd.gdpr_")) and ([5], "u1") in cur.params
