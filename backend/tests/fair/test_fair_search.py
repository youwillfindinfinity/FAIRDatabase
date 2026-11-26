"""The FAIR part of the dataset search (stub cursor): escaping, readable filtering, fail-closed hiding, failures."""
import pytest

from src.datasets import hidden
from src.fair import search, store


class Cur:
    def __init__(self, found=None, fail_on=None, ready=True):
        self.found, self.fail_on, self.ready, self.sql, self.params, self.rows = found or {}, fail_on, ready, [], [], []

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("boom")
        self.rows = []
        if "fair_metadata f" in text:
            self.rows = [(t,) for t in self.found.get("metadata", [])]
        elif "std_reports r" in text:
            self.rows = [(t,) for t in self.found.get("concepts", [])]

    def fetchall(self): return list(self.rows)
    def fetchone(self): return self.rows[0] if self.rows else None


@pytest.fixture(autouse=True)
def stubs(monkeypatch):
    monkeypatch.setattr(store, "tables_ready", lambda cur: getattr(cur, "ready", True))
    monkeypatch.setattr(search, "filter_readable_tables", lambda cur, tables, user, role: [t for t in tables if t != "not_mine"])
    saved = list(hidden._providers)
    hidden.clear()
    yield
    hidden.clear()
    hidden._providers.extend(saved)


def test_titles_subjects_and_concepts_add_datasets_after_the_column_matches():
    cur = Cur({"metadata": ["fair_p1"], "concepts": ["std_p1", "fair_p1"]})
    assert search.add_matches(cur, ["cols_p1"], "pfas", "u1", "tester") == ["cols_p1", "fair_p1", "std_p1"]


def test_like_wildcards_are_escaped_and_the_pattern_is_a_parameter():
    assert search.like_pattern("50%_x\\") == "%50\\%\\_x\\\\%"
    cur = Cur()
    search.add_matches(cur, [], "a%b", "u1", "tester")
    sql = next(s for s in cur.sql if "fair_metadata f" in s)
    assert "ESCAPE '\\'" in sql and "a%b" not in sql
    assert cur.params[cur.sql.index(sql)][:2] == ("%a\\%b%", "%a\\%b%")


def test_both_subqueries_are_tied_to_the_owner_of_the_outer_row():
    cur = Cur()
    search.add_matches(cur, [], "x", "u1", "tester")
    for marker in ("fair_metadata f", "std_reports r"):
        sql = next(s for s in cur.sql if marker in s)
        assert "x.owner_id = m.owner_id" in sql and "m.main_table IN (SELECT x.main_table" in sql


def test_the_concept_query_skips_identifier_columns():
    cur = Cur()
    search.add_matches(cur, [], "name", "u1", "tester")
    sql = next(s for s in cur.sql if "std_reports r" in s)
    assert "IS DISTINCT FROM 'identifier'" in sql


def test_only_readable_datasets_are_added():
    cur = Cur({"metadata": ["not_mine", "fair_p1"]})
    assert search.add_matches(cur, [], "x", "u1", "tester") == ["fair_p1"]


def test_demo_data_hidden_from_this_user_is_never_added_and_a_failing_provider_fails_closed():
    hidden.register_hidden_tables(lambda cur, uid: {"demo_p1"})
    cur = Cur({"metadata": ["demo_p1", "fair_p1"]})
    assert search.add_matches(cur, ["cols_p1"], "x", "admin-id", "admin") == ["cols_p1", "fair_p1"]
    hidden.clear()

    def broken(cur, uid):
        raise RuntimeError("provider down")
    hidden.register_hidden_tables(broken)
    cur = Cur({"metadata": ["demo_p1", "fair_p1"]})
    assert search.add_matches(cur, ["cols_p1"], "x", "admin-id", "admin") == ["cols_p1"]      # nothing unchecked is added
    assert "ROLLBACK TO SAVEPOINT fair_search" in cur.sql


def test_a_failure_adds_nothing_and_leaves_the_transaction_usable():
    cur = Cur({"metadata": ["fair_p1"]}, fail_on="fair_metadata f")
    assert search.add_matches(cur, ["cols_p1"], "x", "u1", "tester") == ["cols_p1"]
    assert "ROLLBACK TO SAVEPOINT fair_search" in cur.sql


def test_a_missing_standardisation_table_only_costs_the_concept_matches():
    cur = Cur({"metadata": ["fair_p1"]}, fail_on="std_reports r")
    assert search.add_matches(cur, [], "x", "u1", "tester") == ["fair_p1"]
    assert "ROLLBACK TO SAVEPOINT fair_search_concepts" in cur.sql


@pytest.mark.parametrize("term", ["", "   ", None, "x" * 81])
def test_empty_or_oversized_terms_do_nothing(term):
    cur = Cur({"metadata": ["fair_p1"]})
    assert search.add_matches(cur, ["a"], term, "u1", "tester") == ["a"] and cur.sql == []


def test_without_the_tables_the_search_is_untouched():
    cur = Cur({"metadata": ["fair_p1"]}, ready=False)
    assert search.add_matches(cur, ["a"], "x", "u1", "tester") == ["a"]
    assert not any("fair_metadata f" in s for s in cur.sql)


def test_a_search_failure_is_logged_without_its_message(caplog):
    class Boom(Cur):
        def execute(self, sql, params=()):
            super().execute(sql, params)
            if "fair_metadata f" in " ".join(sql.split()):
                raise RuntimeError("row (typed-secret) failed")
    search.add_matches(Boom(), [], "x", "u1", "tester")
    assert "RuntimeError" in caplog.text and "typed-secret" not in caplog.text


def test_a_non_admin_never_matches_another_users_fair_text(monkeypatch):
    seen = []

    def readable(cur, tables, user, role):
        seen.append((tuple(tables), user, role))
        return []                                    # nothing of the other user's is readable to this caller
    monkeypatch.setattr(search, "filter_readable_tables", readable)
    cur = Cur({"metadata": ["theirs_p1"], "concepts": ["theirs_std_p1"]})
    assert search.add_matches(cur, ["mine"], "pfas", "me", "tester") == ["mine"]
    assert seen and seen[0][1:] == ("me", "tester")


def test_a_failing_strict_lookup_of_demo_copies_adds_nothing(monkeypatch):
    def provider(cur, uid):
        return set()

    def strict(cur, uid):
        raise RuntimeError("copies lookup failed")
    provider.fail_closed = strict
    hidden.register_hidden_tables(provider)
    cur = Cur({"metadata": ["fair_p1"]})
    assert search.add_matches(cur, ["col"], "pfas", "u1", "tester") == ["col"]
