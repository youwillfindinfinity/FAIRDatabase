"""The Laplace release of means: sensitivity from public bounds, epsilon split, validation (no database)."""
import math
import random

import numpy as np
import pytest

from src.privacy import dp


def rng(seed=1):
    return np.random.default_rng(seed)


@pytest.mark.parametrize("value, ok", [("1", 1.0), (" 0,5 ", 0.5), (10, 10.0), ("0.1", 0.1)])
def test_epsilon_accepts_numbers_in_range(value, ok):
    assert dp.parse_epsilon(value) == ok


@pytest.mark.parametrize("value", ["0", "-1", "0.05", "10.1", "nan", "inf", "-inf", "", "abc", None, "1e999"])
def test_epsilon_refuses_everything_else_with_a_fixed_sentence(value):
    with pytest.raises(dp.DPError, match="Epsilon must be a number between 0.1 and 10"):
        dp.parse_epsilon(value)


@pytest.mark.parametrize("lo, hi", [("5", "5"), ("6", "5"), ("a", "1"), ("0", "inf"), ("nan", "1"), ("0", "1e13"), ("-1e13", "0")])
def test_bounds_must_be_ordinary_numbers_with_lo_below_hi(lo, hi):
    with pytest.raises(dp.DPError):
        dp.parse_bounds(lo, hi)
    assert dp.parse_bounds("0", "70") == (0.0, 70.0) and dp.parse_bounds("-1,5", "2,5") == (-1.5, 2.5)


def test_the_noise_scale_depends_on_the_public_bounds_the_count_and_epsilon_not_on_the_data():
    a = dp.release_means({"x": ([1.0] * 100, 0, 10)}, 1.0, 100, rng())[0]
    b = dp.release_means({"x": (list(np.linspace(0, 10, 100)), 0, 10)}, 1.0, 100, rng())[0]
    assert a.scale == b.scale == pytest.approx(10 / (100 * 1.0))
    c = dp.release_means({"x": ([1.0] * 100, 0, 20)}, 1.0, 100, rng())[0]
    assert c.scale == pytest.approx(2 * a.scale)
    assert dp.release_means({"x": ([1.0] * 200, 0, 10)}, 1.0, 200, rng())[0].scale == pytest.approx(a.scale / 2)


def test_values_are_clipped_to_the_bounds_before_the_mean_is_taken():
    r = dp.release_means({"x": ([-100.0, 5.0, 1000.0, 5.0], 0, 10)}, 1.0, 4, rng())[0]
    assert r.clipped == 2 and r.true_mean == pytest.approx((0 + 5 + 10 + 5) / 4) and r.n == 4 and r.imputed == 0


def test_empty_and_non_finite_cells_count_as_the_middle_of_the_range_and_the_row_count_stays_public():
    # 3 usable values, one NaN, one inf and two rows with no number at all: N is 7, the scale uses 7
    r = dp.release_means({"x": ([1.0, float("nan"), 3.0, float("inf"), 8.0], 0, 10)}, 1.0, 7, rng())[0]
    assert r.n == 7 and r.imputed == 4 and r.scale == pytest.approx(10 / 7)
    assert r.true_mean == pytest.approx((1 + 3 + 8 + 4 * 5.0) / 7)
    assert r.clipped == 0


def test_replacing_one_row_moves_the_released_mean_by_at_most_the_range_over_n_even_with_missing_cells():
    base = [2.0, 9.0, float("nan"), 5.0, 7.0]
    for new in (-50.0, 0.0, 10.0, 99.0, float("nan"), float("inf")):
        for i in range(len(base)):
            other = list(base)
            other[i] = new
            a = dp.release_means({"x": (base, 0, 10)}, 1.0, 6, rng())[0].true_mean     # N 6: one row has no cell at all
            b = dp.release_means({"x": (other, 0, 10)}, 1.0, 6, rng())[0].true_mean
            assert abs(a - b) <= 10 / 6 + 1e-12


def test_epsilon_is_split_equally_over_the_columns_so_the_whole_release_spends_epsilon():
    cols = {"x": ([1.0] * 50, 0, 10), "y": ([2.0] * 50, 0, 10), "z": ([3.0] * 50, 0, 10)}
    out = dp.release_means(cols, 3.0, 50, rng())
    assert [r.epsilon for r in out] == [1.0, 1.0, 1.0] and sum(r.epsilon for r in out) == pytest.approx(3.0)
    assert out[0].scale == pytest.approx(10 / (50 * 1.0))


def test_a_column_without_any_number_more_values_than_rows_and_bad_requests_are_refused():
    with pytest.raises(dp.DPError, match="no numbers"):
        dp.release_means({"x": ([float("nan")], 0, 10)}, 1.0, 5, rng())
    with pytest.raises(dp.DPError, match="more values"):
        dp.release_means({"x": ([1.0] * 6, 0, 10)}, 1.0, 5, rng())
    with pytest.raises(dp.DPError, match="no rows"):
        dp.release_means({"x": ([1.0], 0, 10)}, 1.0, 0, rng())
    with pytest.raises(dp.DPError):
        dp.release_means({}, 1.0, 5, rng())
    with pytest.raises(dp.DPError):
        dp.release_means({f"c{i}": ([1.0], 0, 1) for i in range(13)}, 1.0, 5, rng())


def test_the_same_seed_gives_the_same_noise_and_the_default_source_gives_different_noise():
    cols = {"x": ([1.0] * 10, 0, 10)}
    assert dp.release_means(cols, 1.0, 10, rng(5))[0].noisy_mean == dp.release_means(cols, 1.0, 10, rng(5))[0].noisy_mean
    assert dp.release_means(cols, 1.0, 10)[0].noisy_mean != dp.release_means(cols, 1.0, 10)[0].noisy_mean


def test_the_default_noise_source_is_the_operating_system_one_not_a_seeded_generator(monkeypatch):
    seen = []

    class Spy:
        def random(self):
            seen.append(1)
            return 0.75

    monkeypatch.setattr(dp.secrets, "SystemRandom", Spy)
    dp.release_means({"x": ([1.0] * 10, 0, 10)}, 1.0, 10)
    assert seen == [1]


def test_the_inverse_cdf_has_the_right_shape_and_redraws_the_one_draw_that_would_be_log_of_zero():
    class Fixed:
        def __init__(self, *values):
            self.values = list(values)

        def random(self):
            return self.values.pop(0)

    assert dp.laplace_noise(2.0, Fixed(0.5)) == 0.0
    assert dp.laplace_noise(2.0, Fixed(0.75)) == pytest.approx(-2.0 * math.log(0.5))       # u = 0.25
    assert dp.laplace_noise(2.0, Fixed(0.25)) == pytest.approx(2.0 * math.log(0.5))        # u = -0.25
    redraw = Fixed(0.0, 0.25)                                    # u = -0.5 would be log(0): the second draw is used
    assert dp.laplace_noise(1.0, redraw) == pytest.approx(math.log(0.5)) and redraw.values == []


def test_the_noise_is_laplace_with_the_stated_scale():
    cols = {"x": ([5.0] * 100, 0, 10)}
    g = rng(11)
    errs = np.array([dp.release_means(cols, 2.0, 100, g)[0].noisy_mean - 5.0 for _ in range(4000)])
    scale = 10 / (100 * 2.0)
    assert abs(errs.mean()) < 0.01 and np.abs(errs).mean() == pytest.approx(scale, rel=0.08)   # E|Laplace(b)| = b
    assert (np.abs(errs) > 3 * scale).mean() == pytest.approx(math.exp(-3), abs=0.015)         # P(|X| > t b) = e^-t


def test_a_smaller_epsilon_means_more_noise_and_the_curve_says_how_much():
    curve = dp.error_curve(400, 10, 80, 2, [0.5, 1, 2, 5, 10])
    errors = [e for _, e in curve]
    assert errors == sorted(errors, reverse=True) and curve[0][1] == pytest.approx(70 / (400 * 0.25))
    assert dp.e_to_the(1) == pytest.approx(2.718281828) and dp.e_to_the(10) == pytest.approx(22026.4657, rel=1e-6)
    with pytest.raises(dp.DPError):
        dp.expected_error(0, 0, 1, 1)


def test_a_non_numeric_value_is_a_dp_error_not_a_bare_value_error():
    with pytest.raises(dp.DPError):
        dp.release_means({"a": (["x", 1.0], 0, 10)}, 1.0, 5)


def test_the_row_count_may_be_any_integer_type_but_not_a_bool():
    import numpy as np
    out = dp.release_means({"a": ([1.0, 2.0], 0, 10)}, 1.0, np.int64(5), rng=random.Random(1))
    assert out[0].n == 5
    for bad in (True, 5.0, 0, np.int64(0)):
        with pytest.raises(dp.DPError):
            dp.release_means({"a": ([1.0], 0, 10)}, 1.0, bad)
