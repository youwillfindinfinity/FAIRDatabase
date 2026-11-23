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
    with APP.test_request_context("/demo/board"):
        from flask import session

        session["demo_session_id"] = 7
        assert recorder.overlay_visible() is False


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
