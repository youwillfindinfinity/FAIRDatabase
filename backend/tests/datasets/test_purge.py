"""drop_datasets / drop_owned_datasets with a scripted stub cursor."""
import pytest

from src.datasets import purge


class Cur:
    def __init__(self, rows, budget_table=True, owner="u1", foreign=()):
        self.rows, self.budget_table, self.owner = rows, budget_table, owner
        self.foreign = set(foreign)                 # cleaned names another owner's row cleans to
        self.sql, self.params, self.last = [], [], []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.sql.append(s)
        self.params.append(params)
        if s.startswith("SELECT id, table_name, main_table FROM _fd.metadata_tables"):
            owner, wanted = params                  # the stub honours both parameters
            self.last = [r for r in self.rows if r[2] in wanted and owner == self.owner]
        elif s.startswith("SELECT 1 FROM _fd.metadata_tables o"):
            assert "o.owner_id IS DISTINCT FROM %s" in s and "regexp_replace" in s
            self.last = [(1,)] if params[1] in self.foreign else []
        elif s.startswith("SELECT DISTINCT main_table"):
            self.last = [(m,) for m in sorted({r[2] for r in self.rows})]
        elif s.startswith("SELECT to_regclass('_fd.fl_epsilon_budget')"):
            self.last = [("x" if self.budget_table else None,)]
        else:
            self.last = []

    def fetchall(self):
        return list(self.last)

    def fetchone(self):
        return self.last[0] if self.last else None


ROWS = [(1, "d_aaaaaaaa_p1", "d_aaaaaaaa"), (2, "d_aaaaaaaa_p2", "d_aaaaaaaa"), (3, "e_bbbbbbbb_p1", "e_bbbbbbbb")]


def test_drop_datasets_removes_tables_then_rows():
    cur = Cur(ROWS)
    assert purge.drop_datasets(cur, "u1", ["d_aaaaaaaa", "e_bbbbbbbb"]) == 2
    drops = [s for s in cur.sql if s.startswith("DROP TABLE")]
    assert drops == ['DROP TABLE IF EXISTS _fd."d_aaaaaaaa_p1"',
                     'DROP TABLE IF EXISTS _fd."d_aaaaaaaa_p2"',
                     'DROP TABLE IF EXISTS _fd."e_bbbbbbbb_p1"']
    last = [s for s in cur.sql if s.startswith("DELETE")]
    assert last[-1].startswith("DELETE FROM _fd.metadata_tables WHERE id = ANY")
    assert any("fl_epsilon_budget" in s for s in last)
    assert any("sample_metadata" in s for s in last)


def test_only_the_owners_rows_are_selected():
    cur = Cur(ROWS)
    purge.drop_datasets(cur, "u1", ["d_aaaaaaaa"])
    assert "owner_id = %s" in cur.sql[0] and cur.params[0][0] == "u1"


def test_nothing_to_drop():
    cur = Cur([])
    assert purge.drop_datasets(cur, "u1", []) == 0 and cur.sql == []
    assert purge.drop_datasets(cur, "u1", ["x"]) == 0
    assert not [s for s in cur.sql if s.startswith(("DROP", "DELETE"))]


def test_only_the_requested_dataset_is_dropped():
    cur = Cur(ROWS)
    assert purge.drop_datasets(cur, "u1", ["d_aaaaaaaa"]) == 1
    assert [s for s in cur.sql if s.startswith("DROP TABLE")] == [
        'DROP TABLE IF EXISTS _fd."d_aaaaaaaa_p1"', 'DROP TABLE IF EXISTS _fd."d_aaaaaaaa_p2"']


def test_another_owners_dataset_is_never_dropped():
    cur = Cur(ROWS, owner="someone-else")
    assert purge.drop_datasets(cur, "u1", ["d_aaaaaaaa"]) == 0
    assert not [s for s in cur.sql if s.startswith(("DROP", "DELETE"))]


@pytest.mark.parametrize("raw", ['a"; DROP TABLE x; --', "!!!", "", "a b", "t;x", "..", "-"])
def test_unsafe_or_empty_table_names_are_refused(raw):
    with pytest.raises(ValueError):
        purge.drop_datasets(Cur([(1, raw, "m")]), "u1", ["m"])


def test_a_name_that_differs_from_its_cleaned_form_only_by_dash_and_dot_is_dropped_under_the_cleaned_name():
    cur = Cur([(1, "my-file.v2_p1", "m")])
    assert purge.drop_datasets(cur, "u1", ["m"]) == 1
    assert 'DROP TABLE IF EXISTS _fd."myfilev2_p1"' in cur.sql


def test_budget_table_missing_is_fine():
    cur = Cur(ROWS, budget_table=False)
    assert purge.drop_datasets(cur, "u1", ["d_aaaaaaaa"]) == 1
    assert not any("fl_epsilon_budget WHERE" in s for s in cur.sql)


def test_drop_owned_datasets_takes_every_dataset_of_the_owner():
    cur = Cur(ROWS)
    assert purge.drop_owned_datasets(cur, "u1") == 2


def test_a_table_another_owner_also_cleans_to_is_not_dropped(caplog):
    cur = Cur([(1, "a-b_p1", "m")], foreign={"ab_p1"})
    assert purge.drop_datasets(cur, "u1", ["m"]) == 0
    assert not [s for s in cur.sql if s.startswith(("DROP", "DELETE"))]
    assert "ab_p1" in caplog.text


@pytest.mark.parametrize("raw", ["user_roles", "metadata_tables", "t_p", "x_pN"])
def test_names_without_the_chunk_suffix_are_never_dropped(raw):
    cur = Cur([(1, raw, "m")])
    with pytest.raises(ValueError):
        purge.drop_datasets(cur, "u1", ["m"])
    assert not [s for s in cur.sql if s.startswith(("DROP", "DELETE"))]


def test_purge_skips_names_it_refuses_and_drops_the_rest(caplog):
    rows = [(1, "caf\u00e9_p1", "m1"), (2, "!!!", "m2"), (3, "user_roles", "m3"), (4, "ok_p1", "m4")]
    cur = Cur(rows)
    assert purge.drop_owned_datasets(cur, "u1") == 1
    assert [s for s in cur.sql if s.startswith("DROP TABLE")] == ['DROP TABLE IF EXISTS _fd."ok_p1"']
    assert [p for s, p in zip(cur.sql, cur.params) if s.startswith("DELETE FROM _fd.metadata_tables")] == [([4],)]
