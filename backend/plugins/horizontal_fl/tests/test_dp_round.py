"""One DP aggregation round and its epsilon: clipping, noise added once, increments that add up (no database)."""
import numpy as np
import pytest

from plugins.horizontal_fl import dp_round as dp


def test_every_update_is_clipped_to_the_norm_and_the_sum_gets_noise_once():
    deltas = [np.array([3.0, 4.0]), np.array([0.0, 0.3]), np.array([-6.0, 8.0])]       # norms 5, 0.3, 10
    mean, st = dp.dp_aggregate(deltas, clip_norm=1.0, noise_mult=0.0, rng=np.random.default_rng(1))
    expected = (np.array([0.6, 0.8]) + np.array([0.0, 0.3]) + np.array([-0.6, 0.8])) / 3
    np.testing.assert_allclose(mean, expected, atol=1e-6)
    assert st["clipped"] == 2 and st["sites"] == 3 and st["sigma"] == 0.0 and st["mean_norm"] == pytest.approx((5 + 0.3 + 10) / 3)


def test_the_noise_on_the_mean_is_sigma_over_the_number_of_sites_not_over_its_square_root():
    """Noise is added ONCE to the sum (std z*C) and the sum is divided by n: the mean has std z*C/n. The earlier simulation
    noised each site and averaged, which gives z*C/sqrt(n): more noise than the accountant assumed."""
    n, z, C = 4, 2.0, 0.5
    mean, st = dp.dp_aggregate([np.zeros(20000) for _ in range(n)], C, z, np.random.default_rng(7))
    assert st["sigma"] == z * C
    assert mean.std() == pytest.approx(z * C / n, rel=0.03)
    assert mean.std() != pytest.approx(z * C / np.sqrt(n), rel=0.03)


def test_the_default_generator_is_not_a_fixed_seed():
    d = [np.zeros(50)]
    assert not np.allclose(dp.dp_aggregate(d, 1.0, 1.0)[0], dp.dp_aggregate(d, 1.0, 1.0)[0])


def test_no_updates_is_an_error():
    with pytest.raises(ValueError):
        dp.dp_aggregate([], 1.0, 1.0)


def test_the_increments_of_the_rounds_add_up_to_the_composed_epsilon_and_never_exceed_the_target():
    z = dp.noise_multiplier_for(3.0, 1e-5, 10)
    inc = [dp.epsilon_increment(z, 1e-5, r) for r in range(1, 11)]
    assert sum(inc) == pytest.approx(dp.epsilon_after(z, 1e-5, 10), rel=1e-9)
    assert sum(inc) <= 3.0 + 1e-4 and all(x > 0 for x in inc)
    assert dp.epsilon_after(z, 1e-5, 0) == 0.0


def test_charging_the_cumulative_epsilon_every_round_overspends_about_seven_times():
    """The earlier real path charged epsilon-after-r each round: over 10 rounds that is sum(eps(r)) / eps(10) = 6.88 times the epsilon
    of the run (not 'about threefold')."""
    z = dp.noise_multiplier_for(3.0, 1e-5, 10)
    ratio = sum(dp.epsilon_after(z, 1e-5, r) for r in range(1, 11)) / dp.epsilon_after(z, 1e-5, 10)
    assert ratio == pytest.approx(6.88, abs=0.02)


def test_replacing_one_patient_moves_a_clients_update_by_up_to_2c_so_the_central_noise_is_doubled_and_accounted_that_way():
    z_plain = dp.noise_multiplier_for(3.0, 1e-5, 10)
    z = dp.central_noise_multiplier(3.0, 1e-5, 10)
    assert z == pytest.approx(2 * z_plain) and dp.SENSITIVITY_FACTOR == 2
    assert dp.central_epsilon_after(z, 1e-5, 10) == pytest.approx(3.0, abs=1e-3)
    assert dp.central_epsilon_after(z_plain, 1e-5, 10) == pytest.approx(6.64, abs=0.02)   # the old noise, honestly accounted, is 6.6 not 3
    inc = [dp.central_epsilon_increment(z, 1e-5, r) for r in range(1, 11)]
    assert sum(inc) == pytest.approx(3.0, abs=1e-3) and all(x > 0 for x in inc)


def test_the_two_patients_of_a_replacement_really_are_2c_apart():
    a, b = np.array([0.5, 0.0]), np.array([-0.5, 0.0])                            # two clipped updates of norm C = 0.5
    assert np.linalg.norm(a - b) == pytest.approx(2 * 0.5)
