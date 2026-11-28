"""The background job runner, the rate-limit helper and the budget façade the plugins use (no database)."""
import os
import threading

import pytest

os.environ.setdefault("SECRET_KEY", "x" * 40)

import app as app_module
from kernel import gdpr as kgdpr, jobs, limits


def test_the_facades_expose_what_the_plugin_needs():
    assert {"charge_budgets", "lineage_budgets"} <= set(kgdpr.__all__)
    assert callable(limits.limiter.limit) and callable(limits.user_key)


@pytest.fixture
def app(monkeypatch):
    a = app_module.create_app()
    a.config.update(TESTING=True)
    closed = []

    class DB:
        def close(self): closed.append(1)
    monkeypatch.setattr(jobs, "_connect", lambda: DB())
    a.closed = closed
    return a


def wait_idle(owner):
    for _ in range(100):
        if not jobs.running(owner):
            return
        threading.Event().wait(0.05)


def test_one_job_per_user_at_a_time_and_the_connection_is_closed(app):
    release, started, ran = threading.Event(), threading.Event(), []

    def slow(db, tag):
        started.set()
        release.wait(5)
        ran.append(tag)
    with app.app_context():
        assert jobs.start("u1", slow, "a") is True
        assert started.wait(5) and jobs.running("u1")
        assert jobs.start("u1", slow, "b") is False                 # the same user: refused
        assert jobs.start("u2", lambda db: ran.append("c")) is True  # another user: fine
        release.set()
    wait_idle("u1")
    wait_idle("u2")
    assert sorted(ran) == ["a", "c"] and not jobs.running("u1") and len(app.closed) == 2


def test_a_job_that_raises_is_logged_by_class_only_and_frees_the_user(app, caplog):
    def boom(db):
        raise RuntimeError("secret value 123")
    with app.app_context(), caplog.at_level("ERROR"):
        assert jobs.start("u9", boom) is True
        wait_idle("u9")
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text and not jobs.running("u9")


def test_only_one_of_many_simultaneous_starts_for_one_user_runs(app):
    release, started, ran, results = threading.Event(), threading.Event(), [], []

    def slow(db):
        started.set()
        release.wait(5)
        ran.append(1)
    barrier = threading.Barrier(8)

    def attempt(flask_app):
        with flask_app.app_context():
            barrier.wait(5)
            results.append(jobs.start("race", slow))
    ts = [threading.Thread(target=attempt, args=(app,)) for _ in range(8)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert results.count(True) == 1 and results.count(False) == 7
    release.set()
    wait_idle("race")
    assert ran == [1]


def test_no_database_connection_is_a_failed_job_logged_by_class_only_and_the_user_is_freed(monkeypatch, caplog):
    import config
    monkeypatch.setattr(config, "init_db", lambda: None)
    a = app_module.create_app()
    a.config.update(TESTING=True)
    ran = []
    with a.app_context(), caplog.at_level("ERROR"):
        assert jobs.start("nodb", lambda db: ran.append(1)) is True
        wait_idle("nodb")
    assert ran == [] and "RuntimeError" in caplog.text and not jobs.running("nodb")


def test_announcers_run_when_asked_and_one_that_raises_never_stops_the_page(caplog):
    seen = []
    jobs.add_announcer(lambda db, owner: seen.append(owner))
    jobs.add_announcer(lambda db, owner: (_ for _ in ()).throw(ValueError("secret 42")))

    class DB:
        rolled = 0
        def rollback(self): DB.rolled += 1
    with caplog.at_level("ERROR"):
        jobs.announce(DB(), "u5")
    assert "u5" in seen and "ValueError" in caplog.text and "secret" not in caplog.text and DB.rolled >= 1
