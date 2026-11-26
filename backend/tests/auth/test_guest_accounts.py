"""Guest account lifecycle with fake Supabase admin and database objects."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.auth import guest


class FakeCursor:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=None):
        self.db.statements.append((" ".join(sql.split()), params))
        if self.db.fail_on and self.db.fail_on in sql:
            raise RuntimeError("db failure")

    def fetchall(self):
        return self.db.rows

    def fetchone(self):
        return self.db.rows[0] if self.db.rows else None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeDB:
    def __init__(self, rows=None, fail_on=None):
        self.statements, self.rows, self.fail_on = [], rows or [], fail_on
        self.commits = self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class FakeAdmin:
    def __init__(self, delete_error=None):
        self.created, self.deleted, self.delete_error = [], [], delete_error

    def create_user(self, attrs):
        self.created.append(attrs)
        return SimpleNamespace(user=SimpleNamespace(id="aaaaaaaa-0000-0000-0000-000000000001"))

    def delete_user(self, user_id):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(user_id)


@pytest.fixture(autouse=True)
def _no_hooks():
    saved, saved_post = list(guest._purge_hooks), list(guest._post_purge_hooks)
    guest._purge_hooks.clear()
    guest._post_purge_hooks.clear()
    yield
    guest._purge_hooks.clear()
    guest._purge_hooks.extend(saved)
    guest._post_purge_hooks.clear()
    guest._post_purge_hooks.extend(saved_post)


NOW = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)


def test_create_guest_makes_an_undeliverable_confirmed_account():
    admin, db = FakeAdmin(), FakeDB()
    user_id, email = guest.create_guest(admin, db, ttl_hours=24, now=NOW)
    assert user_id == "aaaaaaaa-0000-0000-0000-000000000001"
    assert email.startswith("guest-") and email.endswith("@guest.invalid")
    attrs = admin.created[0]
    assert attrs["email"] == email and attrs["email_confirm"] is True
    assert len(attrs["password"]) >= 32
    sqls = [s for s, _ in db.statements]
    assert any("_fd.user_roles" in s and "'tester'" in s for s in sqls)
    expires = [p for s, p in db.statements if "_fd.guest_accounts" in s][0][1]
    assert expires == NOW + timedelta(hours=24)
    assert db.commits == 1


def test_create_guest_removes_the_account_if_the_database_fails():
    admin, db = FakeAdmin(), FakeDB(fail_on="_fd.guest_accounts")
    with pytest.raises(RuntimeError):
        guest.create_guest(admin, db, ttl_hours=24, now=NOW)
    assert db.rollbacks == 1
    assert admin.deleted == ["aaaaaaaa-0000-0000-0000-000000000001"]


def test_create_guest_keeps_the_original_error_when_cleanup_fails(caplog):
    admin = FakeAdmin(delete_error=RuntimeError("supabase down"))
    db = FakeDB(fail_on="_fd.guest_accounts")
    with pytest.raises(RuntimeError, match="db failure"):
        guest.create_guest(admin, db, ttl_hours=24, now=NOW)
    assert "aaaaaaaa-0000-0000-0000-000000000001" in caplog.text


def test_active_guest_count_reads_the_count_and_fails_closed():
    assert guest.active_guest_count(FakeDB(rows=[(7,)])) == 7
    db = FakeDB(fail_on="_fd.guest_accounts")
    assert guest.active_guest_count(db) > 10**9
    assert db.rollbacks == 1


def test_purge_runs_hooks_then_deletes_rows_and_account():
    calls = []
    guest.register_purge_hook(lambda cur, uid: calls.append(uid))
    admin, db = FakeAdmin(), FakeDB()
    guest.purge_guest(admin, db, "u1")
    assert calls == ["u1"]
    sqls = [s for s, _ in db.statements]
    assert any(s.startswith("DELETE FROM _fd.user_roles") for s in sqls)
    assert any(s.startswith("DELETE FROM _fd.guest_accounts") for s in sqls)
    assert admin.deleted == ["u1"] and db.commits == 1


def test_purge_keeps_the_rows_when_the_account_cannot_be_deleted():
    admin, db = FakeAdmin(delete_error=RuntimeError("supabase down")), FakeDB()
    with pytest.raises(RuntimeError):
        guest.purge_guest(admin, db, "u1")
    assert db.commits == 0 and db.rollbacks == 1


def test_purge_does_not_treat_free_text_not_found_as_gone():
    admin, db = FakeAdmin(delete_error=RuntimeError("not found somewhere")), FakeDB()
    with pytest.raises(RuntimeError):
        guest.purge_guest(admin, db, "u1")
    assert db.commits == 0


def test_purge_treats_an_already_deleted_account_as_done():
    gone = RuntimeError("User not found")
    gone.status = 404
    admin, db = FakeAdmin(delete_error=gone), FakeDB()
    guest.purge_guest(admin, db, "u1")
    assert db.commits == 1


def test_purge_expired_guests_counts_successes_and_continues_after_a_failure(monkeypatch):
    monkeypatch.setattr(guest, "drop_owned_datasets", lambda cur, uid: 0)  # the stub DB answers every SELECT with user rows
    db = FakeDB(rows=[("u1",), ("u2",)])
    admin = FakeAdmin()
    original = guest.purge_guest

    def flaky(a, d, uid):
        if uid == "u1":
            raise RuntimeError("boom")
        return original(a, d, uid)

    guest.purge_guest = flaky
    try:
        assert guest.purge_expired_guests(admin, db, now=NOW) == 1
    finally:
        guest.purge_guest = original


def test_hooks_register_once():
    def hook(cur, uid):
        pass

    guest.register_purge_hook(hook)
    guest.register_purge_hook(hook)
    assert guest._purge_hooks == [hook]


@pytest.mark.parametrize(
    "value, expected",
    [
        ("/demo/board", "/demo/board"),
        (None, "/demo/"),
        ("", "/demo/"),
        ("https://evil.example/", "/demo/"),
        ("//evil.example/", "/demo/"),
        ("/\\evil.example", "/demo/"),
        ("/\t/evil", "/demo/"),
        ("/\n/evil", "/demo/"),
        ("/\r/evil", "/demo/"),
        ("/ /evil", "/demo/"),
        ("javascript:alert(1)", "/demo/"),
        ("/demo/board?pillar=fair", "/demo/board?pillar=fair"),
        ("/%2F%2Fevil", "/%2F%2Fevil"),
    ],
)
def test_safe_next_only_allows_local_paths(value, expected):
    assert guest.safe_next(value, default="/demo/") == expected


def test_purge_drops_owned_datasets_before_deleting_the_role(monkeypatch):
    order = []
    monkeypatch.setattr(guest, "drop_owned_datasets", lambda cur, uid: order.append(("drop", uid)) or 0)
    guest.register_purge_hook(lambda cur, uid: order.append(("hook", uid)))
    db = FakeDB()
    guest.purge_guest(FakeAdmin(), db, "u1")
    assert order == [("hook", "u1"), ("drop", "u1")]
    assert db.commits == 1


def test_a_failing_drop_rolls_everything_back(monkeypatch):
    def boom(cur, uid):
        raise RuntimeError("drop failed")

    monkeypatch.setattr(guest, "drop_owned_datasets", boom)
    admin, db = FakeAdmin(), FakeDB()
    with pytest.raises(RuntimeError):
        guest.purge_guest(admin, db, "u1")
    assert db.commits == 0 and db.rollbacks == 1 and admin.deleted == []
