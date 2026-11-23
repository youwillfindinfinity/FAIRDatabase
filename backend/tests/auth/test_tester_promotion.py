"""promote_to_tester with a fake database (no DB needed)."""
import logging

import pytest

from src.auth import tester
from src.auth.tester import promote_to_tester


class _Cur:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.db.calls.append((sql, params))
        if self.db.fail_on and self.db.fail_on in sql:
            raise RuntimeError('invalid input value for enum _fd.user_role: "tester"')
        self.db.last = sql

    def fetchone(self):
        return None if self.db.role is None else (self.db.role,)


class _Db:
    def __init__(self, role, fail_on=None, rollback_raises=False):
        self.role, self.fail_on, self.rollback_raises = role, fail_on, rollback_raises
        self.calls, self.commits, self.rollbacks, self.last = [], 0, 0, None

    def cursor(self):
        return _Cur(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_raises:
            raise RuntimeError("connection lost")

    def writes(self):
        return [c for c in self.calls if c[0].lstrip().upper().startswith(("INSERT", "UPDATE"))]


def test_visualizer_is_promoted_with_audit_row():
    db = _Db("visualizer")
    assert promote_to_tester(db, "u1") is True
    assert "FOR UPDATE" in db.calls[0][0]
    sqls = [c[0] for c in db.writes()]
    assert len(sqls) == 2
    assert "_fd.user_roles" in sqls[0] and "'tester'" in sqls[0] + str(db.writes()[0][1])
    assert "_fd.role_audit" in sqls[1]
    assert db.writes()[1][1] == ("u1", "visualizer", "tester", "u1")
    assert db.commits == 1 and db.rollbacks == 0


def test_missing_row_is_treated_like_a_visualizer():
    db = _Db(None)
    assert promote_to_tester(db, "u1") is True
    assert db.writes()[1][1] == ("u1", None, "tester", "u1")
    assert db.commits == 1


@pytest.mark.parametrize("role", ["admin", "curator", "accessor", "tester"])
def test_other_roles_are_left_alone(role):
    db = _Db(role)
    assert promote_to_tester(db, "u1") is False
    assert db.writes() == []
    assert db.commits == 0 and db.rollbacks == 1


def test_database_error_returns_false_and_rolls_back(caplog):
    db = _Db("visualizer", fail_on="INSERT INTO _fd.user_roles")
    with caplog.at_level(logging.WARNING, logger=tester.__name__):
        assert promote_to_tester(db, "u1") is False
    assert db.rollbacks >= 1 and db.commits == 0
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_failing_rollback_does_not_raise():
    db = _Db("visualizer", fail_on="INSERT INTO _fd.user_roles", rollback_raises=True)
    assert promote_to_tester(db, "u1") is False
    assert db.rollbacks >= 1
