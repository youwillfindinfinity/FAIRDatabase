"""store.py against a stub cursor (no database): the SQL it sends, owner scoping, rights checks, erasure."""
import json
import re

import pytest

from fair_helpers import IDENT, WALK
from src.fair import store
from src.fair.checks import assess
from fair_helpers import view as make_view


class Cur:
    def __init__(self, answers=None, rights=None, missing=(), counts=None):
        self.answers, self.missing, self.counts = answers or {}, set(missing), counts or {}
        self.rights = rights if rights is not None else {"SELECT", "INSERT", "UPDATE", "DELETE"}
        self.sql, self.params, self.rows = [], [], []

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        if text.startswith("SELECT CASE WHEN to_regclass"):
            wanted = re.findall(r"has_table_privilege\(to_regclass\(%s\), '(\w+)'\)", text)
            ok = params[0] not in self.missing and set(wanted) <= self.rights and len(wanted) == 4
            self.rows = [(ok,)]
        elif text.startswith("SELECT to_regclass"):
            self.rows = [(None,)] if params[0] in self.missing else [(params[0],)]
        elif text.startswith("SELECT count(*)"):
            table = re.search(r"FROM (_fd\.\w+)", text).group(1)
            self.rows = [(self.counts.get(table, 0),)]
        else:
            self.rows = next((r for p, r in self.answers.items() if text.startswith(p)), [])

    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return list(self.rows)


def test_tables_ready_needs_all_four_rights_on_each_of_the_three_tables_each_checked_on_its_own():
    assert store.tables_ready(Cur()) is True
    for right in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert store.tables_ready(Cur(rights={"SELECT", "INSERT", "UPDATE", "DELETE"} - {right})) is False, right
    for name in store.TABLES:
        assert store.tables_ready(Cur(missing=[name])) is False
    cur = Cur()
    store.tables_ready(cur)
    assert cur.sql[0].count(" AND ") == 3 and "'SELECT,INSERT" not in cur.sql[0]      # joined with AND, never one list
    assert len(cur.params[0]) == 5


def test_save_metadata_is_an_owner_guarded_upsert_under_a_per_dataset_lock():
    cur = Cur()
    store.save_metadata(cur, 7, "u1", WALK)
    assert cur.sql[0].startswith("SELECT pg_advisory_xact_lock") and cur.params[0] == ("fair:7",)
    sql = cur.sql[1]
    assert "ON CONFLICT (dataset_id) DO UPDATE" in sql and "WHERE _fd.fair_metadata.owner_id = EXCLUDED.owner_id" in sql
    params = cur.params[1]
    assert params[0] == 7 and params[1] == "u1" and params[2] == WALK.title
    assert json.loads(params[7]) == [{"name": "Ada Example", "orcid": "", "affiliation": ""}]
    assert json.loads(params[8]) == list(WALK.subjects)


def test_load_metadata_is_keyed_by_the_owner_and_rebuilds_the_objects():
    row = ("T", "P", 2025, "D", "en", [{"name": "Ada", "orcid": "0000-0002-1825-0097"}], ["a", "b"],
           [{"identifier": "x", "identifier_type": "URL", "relation_type": "IsDerivedFrom"}],
           '[{"funder": "F", "award": "G"}]', "prov", "std", "open", "CC0-1.0", "", "")
    cur = Cur({"SELECT title, publisher": [row]})
    md = store.load_metadata(cur, 7, "u1")
    assert md.title == "T" and md.creators[0].orcid == "0000-0002-1825-0097" and md.subjects == ("a", "b")
    assert md.related[0].relation_type == "IsDerivedFrom" and md.funding[0].award == "G"
    assert "owner_id = %s" in cur.sql[0] and cur.params[0] == (7, "u1")
    assert store.load_metadata(Cur(), 7, "u1") is None
    assert store.load_metadata(Cur({"SELECT title, publisher": [("T",) * 15]}), 7, "u1") is None      # unreadable JSON: no crash


def test_new_identifiers_have_the_documented_shape_and_differ():
    ids = {store.new_identifier() for _ in range(50)}
    assert len(ids) == 50 and all(store.IDENTIFIER.match(i) for i in ids)


def test_mint_returns_the_existing_identifier_without_inserting():
    cur = Cur({"SELECT identifier FROM _fd.fair_identifiers": [(IDENT,)]})
    assert store.mint_identifier(cur, 7, "u1") == (IDENT, False)
    assert not any(s.startswith("INSERT") for s in cur.sql)


def test_mint_creates_one_and_retries_a_collision():
    class Racing(Cur):
        def __init__(self): super().__init__(); self.tries = 0
        def execute(self, sql, params=()):
            super().execute(sql, params)
            if " ".join(sql.split()).startswith("INSERT INTO _fd.fair_identifiers"):
                self.tries += 1
                self.rows = [] if self.tries == 1 else [(params[2],)]
    cur = Racing()
    identifier, created = store.mint_identifier(cur, 7, "u1")
    assert created and cur.tries == 2 and store.IDENTIFIER.match(identifier)
    assert "ON CONFLICT DO NOTHING RETURNING" in next(s for s in cur.sql if s.startswith("INSERT"))


def test_mint_gives_up_after_a_few_collisions():
    class Always(Cur):
        def execute(self, sql, params=()):
            super().execute(sql, params)
            if " ".join(sql.split()).startswith("INSERT"):
                self.rows = []
    with pytest.raises(RuntimeError):
        store.mint_identifier(Always(), 7, "u1")


def test_an_identifier_resolves_only_for_its_owner_and_a_malformed_one_never_reaches_the_database():
    cur = Cur({"SELECT dataset_id FROM _fd.fair_identifiers": [(7,)]})
    assert store.dataset_by_identifier(cur, IDENT, "u1") == 7
    assert "owner_id = %s" in cur.sql[0] and cur.params[0] == (IDENT, "u1")
    for bad in ("", "fairdb:short", "fairdb:" + "a" * 20, IDENT + "x", None, "' OR 1=1 --"):
        spy = Cur()
        assert store.dataset_by_identifier(spy, bad, "u1") is None and spy.sql == []


def test_scores_are_recorded_and_read_back_per_owner():
    cur = Cur()
    a = assess(make_view())
    store.record_score(cur, 7, "u1", a)
    assert cur.params[0][:3] == (7, "u1", a.score) and len(json.loads(cur.params[0][3])) == 15
    cur = Cur({"SELECT score, assessed_at": [(87, "t")], "SELECT DISTINCT ON": [(7, 87)]})
    assert store.score_history(cur, 7, "u1") == [{"score": 87, "at": "t"}] and "owner_id = %s" in cur.sql[0]
    assert store.latest_scores(cur, "u1", [7, 8]) == {7: 87} and store.latest_scores(Cur(), "u1", []) == {}


def test_load_view_builds_the_landing_url_only_with_a_base_and_an_identifier(monkeypatch):
    monkeypatch.setattr(store.std_store, "tables_ready", lambda cur: False)
    cur = Cur({"SELECT identifier FROM _fd.fair_identifiers": [(IDENT,)]})
    v = store.load_view(cur, 7, "u1", "https://x.example/")
    assert v.landing_url == f"https://x.example/fair/id/{IDENT}" and v.dictionary == () and v.metadata is None
    assert store.load_view(cur, 7, "u1", "").landing_url == ""


def test_load_view_takes_the_dictionary_from_the_standardised_copy(monkeypatch):
    dictionary = [{"column": "pfoa", "role": "measurement"}]
    monkeypatch.setattr(store.std_store, "tables_ready", lambda cur: True)
    monkeypatch.setattr(store.std_store, "version_row", lambda cur, ds: None)
    monkeypatch.setattr(store.std_store, "latest_version", lambda cur, ds: 99)
    seen = []
    monkeypatch.setattr(store.std_store, "load_report", lambda cur, ds, owner: seen.append((ds, owner)) or (7, {}, dictionary))
    v = store.load_view(Cur(), 7, "u1")
    assert seen == [(99, "u1")] and v.dictionary == tuple(dictionary) and v.processing_recorded and v.derived_link
    monkeypatch.setattr(store.std_store, "version_row", lambda cur, ds: (3, "standardised"))
    store.load_view(Cur(), 7, "u1")
    assert seen[-1] == (7, "u1")                     # a copy uses its own report


def test_a_failing_standardisation_lookup_costs_credit_but_never_breaks_the_page(monkeypatch):
    def boom(cur):
        raise RuntimeError("db")
    monkeypatch.setattr(store.std_store, "tables_ready", boom)
    cur = Cur()
    v = store.load_view(cur, 7, "u1")
    assert v.dictionary == () and not v.processing_recorded
    assert "ROLLBACK TO SAVEPOINT fair_std" in cur.sql


def test_assert_erased_raises_when_any_row_is_left_and_skips_missing_tables():
    store.assert_erased(Cur(), [1, 2])
    store.assert_erased(Cur(counts={"_fd.fair_scores": 3}), [])
    with pytest.raises(store.EraseIncomplete, match="fair_scores"):
        store.assert_erased(Cur(counts={"_fd.fair_scores": 1}), [1])
    store.assert_erased(Cur(missing=list(store.TABLES), counts={"_fd.fair_scores": 1}), [1])


def test_purge_owner_rows_deletes_in_child_first_order_when_every_right_is_held():
    cur = Cur()
    store.purge_owner_rows(cur, "u1")
    deletes = [x for x in cur.sql if x.startswith("DELETE")]
    assert [re.search(r"FROM (_fd\.\w+)", d).group(1) for d in deletes] == list(reversed(store.TABLES))
    assert all("owner_id = %s" in d for d in deletes)


@pytest.mark.parametrize("missing_right", ["DELETE", "INSERT", "UPDATE", "SELECT"])
def test_a_guest_purge_with_the_tables_but_without_all_rights_does_nothing_and_does_not_fail(missing_right):
    cur = Cur(rights={"SELECT", "INSERT", "UPDATE", "DELETE"} - {missing_right}, counts={"_fd.fair_scores": 5})
    store.purge_owner_rows(cur, "u1")
    store.assert_owner_clear(cur, "u1")                    # cannot look, and the cascade removes the rows: no failure
    store.assert_erased(cur, [1])
    assert not any(x.startswith(("DELETE", "SELECT count")) for x in cur.sql)


def test_a_missing_table_means_nothing_to_purge_or_check():
    cur = Cur(missing=["_fd.fair_scores"], counts={"_fd.fair_scores": 5})
    store.purge_owner_rows(cur, "u1")
    store.assert_owner_clear(cur, "u1")
    assert not any(x.startswith(("DELETE", "SELECT count")) for x in cur.sql)


def test_the_check_after_the_drop_fails_loudly_when_rows_remain():
    store.assert_owner_clear(Cur(), "u1")
    with pytest.raises(store.EraseIncomplete, match="fair_metadata"):
        store.assert_owner_clear(Cur(counts={"_fd.fair_metadata": 2}), "u1")
