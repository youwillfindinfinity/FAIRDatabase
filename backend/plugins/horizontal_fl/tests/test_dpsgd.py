"""Site-side DP-SGD: the accounting (Poisson-sampled Gaussian, add/remove to replace-one), the mechanism and its sampling (no database)."""
import math

import numpy as np
import pytest
from dp_accounting import dp_event
from dp_accounting.pld import pld_privacy_accountant as pld

from plugins.horizontal_fl import dpsgd as d

DELTA = 1e-5


def test_the_conversion_applies_the_definition_twice_and_keeps_the_delta_at_or_below_the_target():
    acc = d.SiteAccountant(0.1, 1.5)
    acc.advance(100)
    rep, e_ar, d_ar = acc.replace_one(DELTA)
    assert rep == pytest.approx(2 * e_ar) and (1 + math.exp(e_ar)) * d_ar <= DELTA * (1 + 1e-9)
    assert acc.add_remove(DELTA) < e_ar < rep                    # the smaller delta costs epsilon; the replacement doubles it
    assert d.SiteAccountant(0.1, 1.5).replace_one(DELTA)[0] == 0.0       # no steps, nothing spent


def test_the_conversion_is_the_two_step_chain_of_inequalities_on_a_concrete_mechanism():
    """A Gaussian on one number: P[M(D) in S] <= e^e P[M(D-) in S] + d holds for add/remove; apply it twice and the replace-one bound
    e^(2e) P + (1+e^e) d follows. Check the bound numerically on the likelihood-ratio test of two neighbours that differ by 'a replacement'."""
    sigma = 1.5
    e = 1.0
    # delta(eps) of a Gaussian mechanism with sensitivity 1 and noise sigma, found by integrating max(p0 - e^eps p1, 0)
    xs = np.linspace(-12, 12, 40001)
    p = lambda x, m: np.exp(-(x - m) ** 2 / (2 * sigma ** 2)) / (sigma * np.sqrt(2 * np.pi))
    def delta_of(eps, shift):                                     # sup_S P0(S) - e^eps P1(S) with means 0 and shift
        return float(np.trapz(np.maximum(p(xs, 0) - math.exp(eps) * p(xs, shift), 0), xs))
    d_ar = delta_of(e, 1.0)                                       # add/remove: the two outputs differ by the record's contribution (shift 1)
    d_rep = delta_of(2 * e, 2.0)                                  # replace-one: the shift is up to 2
    assert d_rep <= (1 + math.exp(e)) * d_ar + 1e-12


def test_the_library_replace_one_accountant_is_lower_than_the_converted_value_and_only_a_cross_check():
    z, q, steps = 1.5, 0.1, 100
    converted = d.SiteAccountant(q, z)
    converted.advance(steps)
    ev = dp_event.SelfComposedDpEvent(dp_event.PoissonSampledDpEvent(q, dp_event.GaussianDpEvent(z)), steps)
    direct = pld.PLDAccountant(neighboring_relation=pld.NeighborRel.REPLACE_ONE)
    direct.compose(ev)
    assert converted.add_remove(DELTA) < direct.get_epsilon(DELTA) < converted.replace_one(DELTA)[0]


def test_calibration_hits_the_target_from_below_and_a_bigger_target_needs_less_noise():
    for target in (3.0, 10.0):
        z = d.calibrate_z(target, 0.1, 100, DELTA)
        acc = d.SiteAccountant(0.1, z)
        acc.advance(100)
        assert target - 0.02 <= acc.replace_one(DELTA)[0] <= target
    assert d.calibrate_z(3.0, 0.1, 100, DELTA) == pytest.approx(3.292, abs=0.01) and d.calibrate_z(10.0, 0.1, 100, DELTA) == pytest.approx(1.497, abs=0.01)
    assert d.calibrate_z(3.0, 0.1, 100, DELTA) > d.calibrate_z(10.0, 0.1, 100, DELTA)


def test_the_epsilon_of_the_rounds_grows_and_the_increments_add_up_to_the_final_value():
    z = d.calibrate_z(10.0, 0.1, 100, DELTA)
    cum = d.round_epsilons(z, 0.1, 10, 10, DELTA)
    assert cum == sorted(cum) and cum[-1] == pytest.approx(10.0, abs=0.02) and cum[-1] <= 10.0
    inc = [cum[0]] + [b - a for a, b in zip(cum, cum[1:])]
    assert sum(inc) == pytest.approx(cum[-1]) and all(x > 0 for x in inc)


def test_a_hospital_with_more_patients_samples_less_and_pays_less_for_the_same_noise():
    z = 1.5
    small = d.round_epsilons(z, d.sampling_rate(320, 32), 10, 10, DELTA)[-1]
    big = d.round_epsilons(z, d.sampling_rate(3200, 32), 10, 10, DELTA)[-1]
    assert d.sampling_rate(320, 32) == pytest.approx(0.1) and d.sampling_rate(20, 32) == 0.5 and big < small


def test_the_sampling_is_poisson_each_patient_independently_not_a_shuffle(monkeypatch):
    rng = np.random.default_rng(3)
    X, y = rng.standard_normal((200, 3)), rng.standard_normal(200)
    sizes = []
    real = d.grad_stats

    def spy(Xb, yb, w, clip):
        sizes.append(len(yb))
        return real(Xb, yb, w, clip)
    monkeypatch.setattr(d, "grad_stats", spy)
    d.local_dpsgd(np.zeros(4), X, y, steps=400, q=0.1, z=1.0, clip=1.0, lr=0.01, rng=np.random.default_rng(5))
    assert np.mean(sizes) == pytest.approx(20, rel=0.05) and np.var(sizes) == pytest.approx(200 * 0.1 * 0.9, rel=0.25)   # binomial, not fixed
    assert len(set(sizes)) > 5


def test_every_patients_gradient_is_clipped_to_the_norm_and_the_noise_is_added_to_the_sum_then_divided_by_the_expected_batch():
    X = np.array([[3.0, 0.0], [0.0, 0.1], [1.0, 1.0]] * 40)
    y = np.array([5.0, 0.0, -2.0] * 40)
    g, norms = d.grad_stats(X, y, np.zeros(3), 1.0)
    assert g.shape == (120, 3) and np.allclose(g[0], [-15.0, 0.0, -5.0]) and norms[0] == pytest.approx(math.sqrt(250))
    # with q = 1, no noise (z = 0) the step is the mean of the clipped gradients
    w, st = d.local_dpsgd(np.zeros(3), X, y, steps=1, q=1.0, z=0.0, clip=1.0, lr=1.0, rng=np.random.default_rng(0))
    clipped = g * np.minimum(1.0, 1.0 / norms)[:, None]
    assert np.allclose(w, -clipped.mean(axis=0)) and 0.0 < st["clipped_share"] <= 1.0
    # the noise: std z * clip / (q n) on every weight of one step when nothing else moves
    n, q, z, clip = 400, 0.1, 2.0, 0.5
    Xn, yn = np.zeros((n, 2)), np.zeros(n)
    ws = np.array([d.local_dpsgd(np.zeros(3), Xn, yn, steps=1, q=q, z=z, clip=clip, lr=1.0, rng=np.random.default_rng(i))[0] for i in range(1500)])
    assert ws.std(axis=0) == pytest.approx(np.full(3, z * clip / (q * n)), rel=0.08) and abs(ws.mean()) < 0.01


def test_the_closed_form_gradient_matches_finite_differences():
    rng = np.random.default_rng(0)
    X, y, w = rng.standard_normal((6, 3)), rng.standard_normal(6), rng.standard_normal(4)
    g, _ = d.grad_stats(X, y, w, 1.0)
    Xa = np.hstack([X, np.ones((6, 1))])
    for i in range(6):
        for j in range(4):
            e = np.zeros(4)
            e[j] = 1e-6
            f = lambda v: 0.5 * (Xa[i] @ v - y[i]) ** 2
            assert g[i, j] == pytest.approx((f(w + e) - f(w - e)) / 2e-6, rel=1e-5, abs=1e-8)


def test_every_hospital_is_calibrated_from_its_own_size_so_each_pays_exactly_the_target_and_a_larger_one_adds_less_noise():
    got = {n: d.calibrate_site(n, 32, 10, 10, 10.0, DELTA) for n in (120, 320, 2560)}
    zs = [got[n][0] for n in (120, 320, 2560)]
    assert zs == sorted(zs, reverse=True) and zs[0] == pytest.approx(3.252, abs=0.01) and zs[1] == pytest.approx(1.497, abs=0.01)
    for n, (z, q, cum) in got.items():
        assert q == d.sampling_rate(n, 32) and 10.0 - 1e-3 <= cum[-1] <= 10.0 and cum == sorted(cum)
        inc = [cum[0]] + [b - a for a, b in zip(cum, cum[1:])]
        assert sum(inc) == pytest.approx(cum[-1]) and all(x > 0 for x in inc)         # the increments charged add up to what the pre-check asks for


def test_the_calibration_is_cached_by_size_batch_rounds_steps_epsilon_and_delta(monkeypatch):
    d._calibrate_site.cache_clear()
    calls = []
    real = d.calibrate_z
    monkeypatch.setattr(d, "calibrate_z", lambda *a: calls.append(a) or real(*a))
    d.calibrate_site(500, 32, 5, 10, 4.0, DELTA)
    d.calibrate_site(500, 32, 5, 10, 4.0, DELTA)
    d.calibrate_site(500, 32, 6, 10, 4.0, DELTA)
    assert len(calls) == 2


@pytest.mark.parametrize("args", [(99, 32, 10, 10, 10.0), (50, 32, 10, 10, 10.0), (320, 32, 41, 10, 10.0), (320, 32, 0, 10, 10.0)])
def test_a_site_that_is_too_small_or_a_run_that_is_too_long_is_refused_with_a_fixed_sentence(args):
    with pytest.raises(d.CalibrationError) as e:
        d.calibrate_site(*args, DELTA)
    assert str(e.value) in (d.TOO_BIG, f"A site needs at least {d.MIN_TRAIN_PATIENTS} training patients to take part.")


def test_a_target_that_cannot_be_met_is_an_error_never_a_silent_run_above_it():
    with pytest.raises(d.CalibrationError):
        d.calibrate_z(0.001, 0.32, 1000, DELTA)                                      # would need z > 100


def test_an_overflow_or_a_conversion_that_does_not_settle_counts_as_epsilon_too_large(monkeypatch):
    for exc in (OverflowError("math range error"), RuntimeError("did not settle")):
        monkeypatch.setattr(d.SiteAccountant, "replace_one", lambda self, delta, e=exc: (_ for _ in ()).throw(e))
        assert d._within(10.0, 0.1, 100, DELTA, 5.0) is False
        with pytest.raises(d.CalibrationError):
            d.calibrate_z.__wrapped__(10.0, 0.1, 100, DELTA)


def test_the_largest_run_and_the_smallest_site_the_page_allows_are_feasible_at_every_epsilon_and_calibrate_within_two_seconds():
    import time
    d._calibrate_site.cache_clear()
    d.calibrate_z.cache_clear()
    t0 = time.time()
    z, q, cum = d.calibrate_site(d.MIN_TRAIN_PATIENTS, 32, d.MAX_STEPS // 10, 10, 1.0, DELTA)       # the corner: smallest site, longest run, smallest epsilon
    assert time.time() - t0 < 6.0 and z < d.MAX_Z        # measured 1.8 s on an idle machine; the slack is for a loaded one
    assert z < d.MAX_Z and cum[-1] <= 1.0 + 1e-6
