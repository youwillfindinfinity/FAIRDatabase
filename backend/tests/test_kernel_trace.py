"""kernel.trace: behind-the-scenes events."""
import logging

import pytest
from flask import Flask, g

from kernel import trace


@pytest.fixture(autouse=True)
def _restore_listeners():
    saved = list(trace._listeners)
    trace.clear_listeners()
    yield
    trace.clear_listeners()
    trace._listeners.extend(saved)


def test_emit_without_listeners_does_nothing():
    assert trace.emit("x.happened", plain="Something happened.") is None


def test_listener_receives_the_event():
    seen = []
    trace.add_listener(seen.append)
    ev = trace.emit(
        "fair.score_computed", plain="Score is 72.", technical={"score": 72},
        pillar="fair",
    )
    assert seen == [ev]
    assert ev.event == "fair.score_computed"
    assert ev.technical == {"score": 72}
    assert ev.pillar == "fair"
    assert ev.user is None
    assert ev.ts > 0


def test_listener_added_twice_is_called_once():
    seen = []
    trace.add_listener(seen.append)
    trace.add_listener(seen.append)
    trace.emit("a.b", plain="p")
    assert len(seen) == 1


def test_failing_listener_does_not_stop_others(caplog):
    seen = []

    def broken(ev):
        raise RuntimeError("boom")

    trace.add_listener(broken)
    trace.add_listener(seen.append)
    with caplog.at_level(logging.ERROR):
        trace.emit("a.b", plain="p")
    assert len(seen) == 1
    assert "trace listener" in caplog.text


def test_without_data_drops_data_fields():
    trace.add_listener(lambda ev: None)
    ev = trace.emit(
        "intake.pseudonyms_viewed", plain="IDs were hashed.",
        technical={"example_before": "P-0042", "example_after": "7f3a", "algorithm": "HMAC-SHA256"},
        data_fields=("example_before", "example_after"),
    )
    assert ev.without_data() == {"algorithm": "HMAC-SHA256"}


def test_unknown_pillar_is_dropped_with_a_warning(caplog):
    seen = []
    trace.add_listener(seen.append)
    with caplog.at_level(logging.WARNING):
        ev = trace.emit("a.b", plain="p", pillar="marketing")
    assert seen == [ev]
    assert ev.pillar is None
    assert "unknown trace pillar" in caplog.text


def test_single_string_data_fields_is_one_field_name():
    trace.add_listener(lambda ev: None)
    ev = trace.emit(
        "a.b", plain="p", technical={"example": "P-0042", "n": 1},
        data_fields="example",
    )
    assert ev.without_data() == {"n": 1}


def test_malformed_call_never_raises(caplog):
    seen = []
    trace.add_listener(seen.append)
    with caplog.at_level(logging.ERROR):
        assert trace.emit("a.b", plain="p", technical=[1]) is None
    assert seen == []
    assert "could not build trace event" in caplog.text


def test_technical_is_copied():
    trace.add_listener(lambda ev: None)
    tech = {"n": 1}
    ev = trace.emit("a.b", plain="p", technical=tech)
    tech["n"] = 2
    assert ev.technical == {"n": 1}


def test_user_is_taken_from_the_request():
    seen = []
    trace.add_listener(seen.append)
    app = Flask(__name__)
    with app.test_request_context("/"):
        g.user = "11111111-1111-1111-1111-111111111111"
        trace.emit("a.b", plain="p")
    assert seen[0].user == "11111111-1111-1111-1111-111111111111"
