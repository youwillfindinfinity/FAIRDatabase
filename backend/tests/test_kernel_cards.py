"""kernel.cards: plugin templates shown on the dashboard home."""
import logging

import pytest

from kernel import cards


@pytest.fixture(autouse=True)
def _remove_test_cards():
    yield
    for name in [k for k in cards._cards if k.startswith("t_")]:
        del cards._cards[name]


def test_active_lists_templates_whose_condition_holds():
    cards.register("t_a.html", lambda: True)
    cards.register("t_b.html", lambda: False)
    shown = cards.active()
    assert "t_a.html" in shown and "t_b.html" not in shown


def test_registering_again_replaces_the_condition():
    cards.register("t_a.html", lambda: False)
    cards.register("t_a.html", lambda: True)
    assert "t_a.html" in cards.active()


def test_failing_condition_is_skipped(caplog):
    def broken():
        raise RuntimeError("x")

    cards.register("t_bad.html", broken)
    cards.register("t_ok.html", lambda: True)
    with caplog.at_level(logging.ERROR):
        shown = cards.active()
    assert "t_ok.html" in shown and "t_bad.html" not in shown
    assert "t_bad.html" in caplog.text


def test_clear_empties_the_registry():
    saved = dict(cards._cards)
    cards.register("t_a.html", lambda: True)
    cards.clear()
    assert cards.active() == []
    cards._cards.update(saved)
