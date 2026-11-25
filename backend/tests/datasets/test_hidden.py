"""Hidden-tables registry and where it is applied (no database)."""
import logging

import pytest

from src.dashboard import helpers
from src.datasets import hidden


class Cur:
    """Plain stub: records statements, never raises."""

    def __init__(self):
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append(" ".join(str(sql).split()))

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _clean():
    saved = list(hidden._providers)
    hidden.clear()
    yield
    hidden.clear()
    hidden._providers.extend(saved)


def test_no_provider_touches_no_cursor():
    cur = Cur()
    assert hidden.hidden_tables_for(cur, "u") == set() and cur.sql == []


def test_union_of_providers():
    hidden.register_hidden_tables(lambda cur, uid: {"a"})
    hidden.register_hidden_tables(lambda cur, uid: {"b", "a"})
    assert hidden.hidden_tables_for(Cur(), "u") == {"a", "b"}


def test_registering_twice_counts_once():
    p = lambda cur, uid: {"a"}
    hidden.register_hidden_tables(p)
    hidden.register_hidden_tables(p)
    assert hidden._providers == [p]


def test_failing_provider_is_skipped_and_logged(caplog):
    def broken(cur, uid):
        raise RuntimeError("boom")

    hidden.register_hidden_tables(broken)
    hidden.register_hidden_tables(lambda cur, uid: {"x"})
    cur = Cur()
    with caplog.at_level(logging.ERROR):
        assert hidden.hidden_tables_for(cur, "u") == {"x"}
    assert "hidden-tables provider" in caplog.text
    assert any(s.startswith("ROLLBACK TO SAVEPOINT") for s in cur.sql)


def test_filter_hidden_keeps_order():
    hidden.register_hidden_tables(lambda cur, uid: {"b"})
    assert hidden.filter_hidden(Cur(), ["a", "b", "c"], "u") == ["a", "c"]


class OwnerCur(Cur):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def fetchall(self):
        return [(t,) for t in self.rows]


@pytest.mark.parametrize("role", ["admin", "curator", "tester", "accessor"])
def test_filter_readable_tables_hides_for_every_role(role):
    hidden.register_hidden_tables(lambda cur, uid: {"demo_t"})
    cur = OwnerCur(["mine", "demo_t"])
    out = helpers.filter_readable_tables(cur, ["mine", "demo_t"], "u", role)
    assert "demo_t" not in out


def test_filter_owned_tables_hides_for_admin():
    hidden.register_hidden_tables(lambda cur, uid: {"demo_t"})
    assert helpers.filter_owned_tables(Cur(), ["mine", "demo_t"], "u", "admin") == ["mine"]


class Conn:
    def cursor(self): return Cur()
    def rollback(self): pass


STATS = {"tables": [{"name": "demo_t", "rows": 5, "columns": 3}, {"name": "mine", "rows": 2, "columns": 4}],
         "metadata": [{"table_name": "demo_t"}, {"table_name": "mine"}], "summary": {}}


@pytest.mark.parametrize("role", ["admin", "curator", "accessor", "visualizer"])
def test_visualisation_stats_drop_hidden_tables_for_every_role(role):
    from flask import Flask, g
    from src.visualization.routes import _scope_stats_to_tester
    hidden.register_hidden_tables(lambda cur, uid: {"demo_t"})
    with Flask(__name__).test_request_context("/"):
        g.user, g.role = "u", role
        out = _scope_stats_to_tester(Conn(), STATS)
    assert [t["name"] for t in out["tables"]] == ["mine"]
    assert out["summary"]["total_datasets"] == 1 and out["summary"]["total_rows"] == 2
    assert [m["table_name"] for m in out["metadata"]] == ["mine"]


@pytest.mark.parametrize("role", ["admin", "tester"])
def test_visualisation_stats_are_none_when_nothing_is_left(role):
    from flask import Flask, g
    from src.visualization.routes import _scope_stats_to_tester
    hidden.register_hidden_tables(lambda cur, uid: {"demo_t", "mine"})
    with Flask(__name__).test_request_context("/"):
        g.user, g.role = "u", role
        assert _scope_stats_to_tester(Conn(), STATS) is None


@pytest.mark.parametrize("bad", [[1, 2], "str"])
def test_tester_with_a_non_dict_payload_gets_none(bad):
    from flask import Flask, g
    from src.visualization.routes import _scope_stats_to_tester
    with Flask(__name__).test_request_context("/"):
        g.user, g.role = "u", "tester"
        assert _scope_stats_to_tester(Conn(), bad) is None


def test_failure_after_hidden_names_are_known_never_returns_hidden_tables():
    from flask import Flask, g
    from src.visualization.routes import _scope_stats_to_tester
    hidden.register_hidden_tables(lambda cur, uid: {"demo_t"})
    stats = {"tables": [{"name": "demo_t", "rows": 5, "columns": 3}, {"name": "mine", "rows": 2}],
             "metadata": [], "summary": {}}
    with Flask(__name__).test_request_context("/"):
        g.user, g.role = "u", "admin"
        assert _scope_stats_to_tester(Conn(), stats) is None


def test_rollback_failure_is_logged_at_warning(caplog):
    class BadCur(Cur):
        def execute(self, sql, params=()):
            if str(sql).startswith("ROLLBACK"):
                raise RuntimeError("no rollback")
            super().execute(sql, params)

    def broken(cur, uid):
        raise RuntimeError("boom")

    hidden.register_hidden_tables(broken)
    with caplog.at_level(logging.WARNING):
        hidden.hidden_tables_for(BadCur(), "u")
    assert any(r.levelno == logging.WARNING and "rollback to savepoint" in r.getMessage() for r in caplog.records)


def test_hidden_from_strangers_is_true_only_for_tables_a_provider_hides():
    hidden.register_hidden_tables(lambda cur, uid: {"demo_p1"})
    assert hidden.hidden_from_strangers(Cur(), ["demo_p1", "other"]) is True
    assert hidden.hidden_from_strangers(Cur(), ["other"]) is False


def test_hidden_from_strangers_raises_when_a_provider_fails_but_the_lists_stay_fail_open():
    def broken(cur, uid):
        raise RuntimeError("boom")

    hidden.register_hidden_tables(lambda cur, uid: {"demo_t"})
    hidden.register_hidden_tables(broken)
    assert hidden.hidden_tables_for(Cur(), "u") == {"demo_t"}            # lists: the failing provider is skipped
    with pytest.raises(hidden.HiddenLookupError):
        hidden.hidden_from_strangers(Cur(), ["demo_t"])
