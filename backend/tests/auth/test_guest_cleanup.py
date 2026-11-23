"""One purge run at a time, and a thread that repeats it."""
import threading
import time

from flask import Flask

from src.auth import guest_cleanup


class LockCursor:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=None):
        self.db.sql.append(sql)

    def fetchone(self):
        return (self.db.got_lock,)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class LockDB:
    def __init__(self, got_lock):
        self.got_lock, self.sql, self.commits = got_lock, [], 0

    def cursor(self):
        return LockCursor(self)

    def commit(self):
        self.commits += 1


def test_runs_the_purge_and_releases_the_lock(monkeypatch):
    db = LockDB(got_lock=True)
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)
    n = guest_cleanup.run_purge_once(Flask(__name__), purge=lambda admin, d: 3, admin=object())
    assert n == 3
    assert any("pg_advisory_unlock" in s for s in db.sql)


def test_skips_when_another_worker_holds_the_lock(monkeypatch):
    db = LockDB(got_lock=False)
    monkeypatch.setattr(guest_cleanup, "get_db", lambda: db)
    called = []
    n = guest_cleanup.run_purge_once(
        Flask(__name__), purge=lambda a, d: called.append(1) or 1, admin=object()
    )
    assert n == 0 and called == []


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
