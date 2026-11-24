"""Tester and curator share the own-data rule in the ownership helpers.

No database: a fake cursor answers each query from a small in-memory model
of ``_fd.metadata_tables`` (owner per table) and ``_fd.dataset_grants``.
"""

import os
import secrets

import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

from src.dashboard import helpers

ME = "me-uuid"
OTHER = "other-uuid"
# table_name -> (dataset id, owner)
TABLES = {"mine": (1, ME), "theirs": (2, OTHER)}
# grants given to ME on the other user's dataset
GRANTS = {(2, ME)}


class FakeCur:
    def __init__(self):
        self._rows = []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        grant_based = "dataset_grants" in s
        if s.startswith("SELECT table_name FROM _fd.metadata_tables"):
            uid, names = params
            self._rows = [(n,) for n in names
                          if n in TABLES and TABLES[n][1] == uid]
        elif s.startswith("SELECT owner_id FROM _fd.metadata_tables"):
            (ds,) = params
            self._rows = [(o,) for (i, o) in TABLES.values() if i == ds]
        elif s.startswith("SELECT 1 FROM _fd.metadata_tables m"):
            name, uid, uid2 = params
            ok = name in TABLES and (
                TABLES[name][1] == uid
                or (grant_based and (TABLES[name][0], uid2) in GRANTS))
            self._rows = [(1,)] if ok else []
        elif s.startswith("SELECT m.table_name"):
            names, uid, uid2 = params
            self._rows = [(n,) for n in names if n in TABLES and (
                TABLES[n][1] == uid or (TABLES[n][0], uid2) in GRANTS)]
        elif s.startswith("SELECT 1 FROM _fd.metadata_tables"):
            name, uid = params
            ok = name in TABLES and TABLES[name][1] == uid
            self._rows = [(1,)] if ok else []
        else:
            raise AssertionError("unexpected query: " + s)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


ROLES = ["curator", "tester"]


@pytest.mark.parametrize("role", ROLES)
def test_filter_owned_tables(role):
    out = helpers.filter_owned_tables(FakeCur(), ["mine", "theirs"], ME, role)
    assert out == ["mine"]


@pytest.mark.parametrize("role", ROLES)
def test_filter_readable_tables_ignores_grants(role):
    out = helpers.filter_readable_tables(FakeCur(), ["mine", "theirs"], ME, role)
    assert out == ["mine"]


@pytest.mark.parametrize("role", ROLES)
def test_assert_can_modify_table(role):
    helpers.assert_can_modify_table(FakeCur(), "mine", ME, role)
    with pytest.raises(PermissionError):
        helpers.assert_can_modify_table(FakeCur(), "theirs", ME, role)


@pytest.mark.parametrize("role", ROLES)
def test_assert_can_modify_dataset(role):
    helpers.assert_can_modify_dataset(FakeCur(), 1, ME, role)
    with pytest.raises(PermissionError):
        helpers.assert_can_modify_dataset(FakeCur(), 2, ME, role)


@pytest.mark.parametrize("role", ROLES)
def test_assert_can_read_table_ignores_grants(role):
    helpers.assert_can_read_table(FakeCur(), "mine", ME, role)
    with pytest.raises(PermissionError):
        helpers.assert_can_read_table(FakeCur(), "theirs", ME, role)


def test_accessor_still_gets_grants_and_visualizer_nothing():
    assert helpers.filter_readable_tables(
        FakeCur(), ["mine", "theirs"], ME, "accessor") == ["mine", "theirs"]
    assert helpers.filter_readable_tables(
        FakeCur(), ["mine"], ME, "visualizer") == []
    with pytest.raises(PermissionError):
        helpers.assert_can_modify_table(FakeCur(), "mine", ME, "visualizer")
    with pytest.raises(PermissionError):
        helpers.assert_can_modify_dataset(FakeCur(), 1, ME, "accessor")


@pytest.mark.parametrize("role", ROLES)
def test_no_user_is_refused(role):
    assert helpers.filter_owned_tables(FakeCur(), ["mine"], None, role) == []
    assert helpers.filter_readable_tables(FakeCur(), ["mine"], None, role) == []
    with pytest.raises(PermissionError):
        helpers.assert_can_modify_table(FakeCur(), "mine", None, role)
    with pytest.raises(PermissionError):
        helpers.assert_can_read_table(FakeCur(), "mine", None, role)
