"""One purge run at a time, and a thread that repeats it."""
import threading
import time

import pytest

from flask import Flask

from src.auth import guest_cleanup


class LockCursor:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=None):
        self.db.sql.append(sql)
        if self.db.fail_on and self.db.fail_on in sql:
            raise RuntimeError("boom")

    def fetchone(self):
        return (self.db.got_lock,)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class LockDB:
    def __init__(self, got_lock):
        self.got_lock, self.sql, self.commits, self.rollbacks = got_lock, [], 0, 0
        self.fail_on = None

    def cursor(self):
        return LockCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_runs_the_purge_and_releases_the_lock(monkeypatch):
    db = LockDB(got_lock=True)
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)
    n = guest_cleanup.run_purge_once(Flask(__name__), purge=lambda admin, d: 3, admin=object())
    assert n == 3
    assert any("pg_advisory_unlock" in s for s in db.sql)
    assert db.commits == 1


def test_skips_when_another_worker_holds_the_lock(monkeypatch):
    db = LockDB(got_lock=False)
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)
    called = []
    n = guest_cleanup.run_purge_once(
        Flask(__name__), purge=lambda a, d: called.append(1) or 1, admin=object()
    )
    assert n is None and called == [] and db.rollbacks == 1


def test_purge_error_propagates_but_unlock_and_rollback_happen(monkeypatch):
    db = LockDB(got_lock=True)
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)

    def bad(admin, d):
        raise ValueError("purge broke")

    with pytest.raises(ValueError):
        guest_cleanup.run_purge_once(Flask(__name__), purge=bad, admin=object())
    assert any("pg_advisory_unlock" in s for s in db.sql)
    assert db.rollbacks >= 1


def test_no_database_returns_none(monkeypatch):
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: None)
    assert guest_cleanup.run_purge_once(Flask(__name__), purge=lambda a, d: 1, admin=object()) is None


def test_failed_unlock_does_not_mask_the_result(monkeypatch):
    db = LockDB(got_lock=True)
    db.fail_on = "pg_advisory_unlock"
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)
    n = guest_cleanup.run_purge_once(Flask(__name__), purge=lambda a, d: 2, admin=object())
    assert n == 2 and db.rollbacks >= 1


def test_purge_thread_starts_once_on_first_request(monkeypatch):
    calls = []
    monkeypatch.setattr(guest_cleanup, "start_purge_thread", lambda app, interval_s=3600: calls.append(1))
    app = Flask(__name__)
    app.add_url_rule("/x", "x", lambda: "ok")
    guest_cleanup.install_purge_on_first_request(app)
    c = app.test_client()
    assert c.get("/x").status_code == 200
    assert c.get("/x").status_code == 200
    assert calls == [1]


def test_thread_repeats_until_stopped(monkeypatch):
    runs = []
    monkeypatch.setattr(guest_cleanup, "run_purge_once", lambda app: runs.append(1) or 0)
    stop = threading.Event()
    t = guest_cleanup.start_purge_thread(Flask(__name__), interval_s=0.01, stop=stop)
    deadline = time.monotonic() + 5
    while len(runs) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    stop.set()
    t.join(timeout=2)
    assert not t.is_alive() and len(runs) >= 3


def test_failed_thread_start_is_logged_and_retried(monkeypatch, caplog):
    calls = []

    def start(app, interval_s=3600):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("cannot start thread")

    monkeypatch.setattr(guest_cleanup, "start_purge_thread", start)
    app = Flask(__name__)
    app.add_url_rule("/x", "x", lambda: "ok")
    guest_cleanup.install_purge_on_first_request(app)
    c = app.test_client()
    with caplog.at_level("ERROR"):
        assert c.get("/x").status_code == 200
    assert "Could not start the guest purge thread" in caplog.text
    assert c.get("/x").status_code == 200  # retried, now succeeds
    assert c.get("/x").status_code == 200
    assert calls == [1, 1]


def test_failed_rollback_does_not_mask_the_purge_error(monkeypatch):
    db = LockDB(got_lock=True)

    def broken_rollback():
        raise RuntimeError("connection closed")

    db.rollback = broken_rollback
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)

    def bad(admin, d):
        raise ValueError("purge broke")

    with pytest.raises(ValueError, match="purge broke"):
        guest_cleanup.run_purge_once(Flask(__name__), purge=bad, admin=object())
