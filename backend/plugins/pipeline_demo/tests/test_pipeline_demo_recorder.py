"""Buffering of trace events and when the overlay shows."""
import logging

from flask import Flask, g

from kernel.trace import TraceEvent
from plugins.pipeline_demo import recorder

APP = Flask(__name__)
APP.secret_key = "test"
EV = TraceEvent("intake.dataset_loaded", "Loaded.", {"rows": 3})


def test_events_are_ignored_outside_a_demo_session():
    with APP.test_request_context("/dashboard/"):
        recorder.on_trace(EV)
        assert getattr(g, recorder._BUFFER, None) is None


def test_events_are_buffered_inside_a_demo_session():
    with APP.test_request_context("/dashboard/"):
        from flask import session

        session["demo_session_id"] = 7
        recorder.on_trace(EV)
        recorder.on_trace(EV)
        assert getattr(g, recorder._BUFFER) == [EV, EV]


def test_overlay_shows_in_a_session_but_not_on_demo_pages():
    with APP.test_request_context("/dashboard/"):
        from flask import session

        assert recorder.overlay_visible() is False
        session["demo_session_id"] = 7
        assert recorder.overlay_visible() is True
    with APP.test_request_context("/demo/stories"):
        from flask import session

        session["demo_session_id"] = 7
        assert recorder.overlay_visible() is False
    with APP.test_request_context("/demo/board"):   # the board shows it, so Show me can point at its buttons
        from flask import session

        session["demo_session_id"] = 7
        assert recorder.overlay_visible() is True


def test_flush_without_events_returns_the_response_untouched():
    with APP.test_request_context("/"):
        resp = object()
        assert recorder.flush_events(resp) is resp


def test_catalogue_mismatch_is_logged(caplog):
    with caplog.at_level(logging.WARNING, logger=recorder.__name__):
        recorder.warn_if_off_catalogue(EV)  # catalogued event, payload lacks fields
    assert "does not match the catalogue" in caplog.text
    assert "intake.dataset_loaded" in caplog.text


def test_uncatalogued_events_are_not_logged(caplog):
    drawer_only = TraceEvent("some.drawer_only_event", "Hello.", {"x": 1})
    with caplog.at_level(logging.WARNING, logger=recorder.__name__):
        recorder.warn_if_off_catalogue(drawer_only)
    assert caplog.text == ""


# --- flush_events safety -------------------------------------------------


class _Resp:
    def __init__(self, status_code=200):
        self.status_code = status_code


class _FakeDb:
    def __init__(self, calls, rollback_raises=False):
        self.calls = calls
        self.rollback_raises = rollback_raises

    def rollback(self):
        self.calls.append("rollback")
        if self.rollback_raises:
            raise RuntimeError("connection closed")


def _flush_ctx(monkeypatch, *, status=200, user="u", db=True, sid=7,
               rollback_raises=False, record_raises=False):
    """Run flush_events with a one-event buffer; return (response, calls)."""
    calls = []

    def fake_record(db_, session_id, owner_id, events):
        calls.append("record")
        if record_raises:
            raise RuntimeError("boom")
        return []

    monkeypatch.setattr(recorder, "record_events", fake_record)
    with APP.test_request_context("/dashboard/"):
        from flask import session

        if sid is not None:
            session["demo_session_id"] = sid
        if user is not None:
            g.user = user
        if db:
            g.db = _FakeDb(calls, rollback_raises)
        setattr(g, recorder._BUFFER, [EV])
        resp = _Resp(status)
        out = recorder.flush_events(resp)
        assert out is resp
    return calls


def test_flush_happy_path_rolls_back_before_recording(monkeypatch):
    assert _flush_ctx(monkeypatch) == ["rollback", "record"]


def test_flush_drops_events_of_failed_requests(monkeypatch):
    assert _flush_ctx(monkeypatch, status=400) == []
    assert _flush_ctx(monkeypatch, status=500) == []


def test_flush_records_nothing_without_session_user_or_db(monkeypatch):
    assert _flush_ctx(monkeypatch, sid=None) == []
    assert _flush_ctx(monkeypatch, user=None) == []
    assert _flush_ctx(monkeypatch, db=False) == []


def test_flush_survives_record_failure(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger=recorder.__name__):
        calls = _flush_ctx(monkeypatch, record_raises=True)
    assert calls == ["rollback", "record", "rollback"]
    assert "could not record demo events" in caplog.text


def test_flush_survives_a_dead_connection(monkeypatch):
    calls = _flush_ctx(monkeypatch, rollback_raises=True, record_raises=True)
    assert calls == ["rollback", "record", "rollback"]


# --- helpers -------------------------------------------------------------


def test_json_safe_cleans_values():
    safe = recorder._json_safe
    assert safe(float("nan")) is None
    assert safe(float("inf")) is None
    assert safe(1.5) == 1.5
    assert safe("a\u0000b") == "ab"
    long = safe("x" * 5000)
    assert len(long) == 2001 and long.endswith("…")
    assert safe({("a", 1): (1, 2), 3: {4}}) == {"('a', 1)": [1, 2], "3": [4]}
    assert safe(object()).startswith("<object")


def test_overlay_only_hidden_on_demo_paths():
    from flask import session

    with APP.test_request_context("/demographics"):
        session["demo_session_id"] = 7
        assert recorder.overlay_visible() is True
    with APP.test_request_context("/demo"):
        session["demo_session_id"] = 7
        assert recorder.overlay_visible() is False


def test_start_session_rejects_bad_mode_before_touching_the_db():
    class Boom:
        def cursor(self, *a, **k):
            raise AssertionError("db touched")

    import pytest

    with pytest.raises(ValueError):
        recorder.start_session(Boom(), "o", "pfas", "nonsense")


def test_warn_if_off_catalogue_never_raises():
    recorder.warn_if_off_catalogue(TraceEvent("intake.dataset_loaded", "x", None))


def test_load_session_raises_when_the_row_vanishes(monkeypatch):
    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a): pass
        def fetchone(self): return None

    class Db:
        def cursor(self, **kw): return Cur()

    monkeypatch.setattr(recorder, "assert_owns", lambda *a, **k: None)
    import pytest
    with pytest.raises(FileNotFoundError):
        recorder.load_session(Db(), 5)
