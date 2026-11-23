"""config._env_number: only finite, positive numbers are accepted."""
import pytest

from config import _env_number


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "0", "-3", "abc", ""])
def test_bad_values_fall_back_to_the_default(monkeypatch, raw):
    monkeypatch.setenv("X_NUM", raw)
    assert _env_number("X_NUM", 24.0, float) == 24.0


def test_negative_int_and_zero_int_fall_back(monkeypatch):
    for raw in ("0", "-5"):
        monkeypatch.setenv("X_NUM", raw)
        assert _env_number("X_NUM", 200, int) == 200


def test_good_values_are_used(monkeypatch):
    monkeypatch.setenv("X_NUM", "2.5")
    assert _env_number("X_NUM", 24.0, float) == 2.5
    monkeypatch.setenv("X_NUM", "7")
    assert _env_number("X_NUM", 200, int) == 7


def test_unset_uses_the_default(monkeypatch):
    monkeypatch.delenv("X_NUM", raising=False)
    assert _env_number("X_NUM", 24.0, float) == 24.0
