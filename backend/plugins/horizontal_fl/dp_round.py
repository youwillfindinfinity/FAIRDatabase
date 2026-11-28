"""The CENTRAL private aggregation of the real submission path, and the epsilon it costs. Pure numpy; no database.

Used where real clients upload their updates to the server (``submit_gradients``) and by the synthetic simulation: every
client's update (its weight DELTA) is clipped to L2 norm C, the clipped updates are SUMMED, Gaussian noise of standard deviation
``z * C`` is added ONCE to the sum, and the sum is divided by the number of clients (equal weights: a weight that depends on a
client's patient count would make the sensitivity depend on data).

What the guarantee is, and is not. **The aggregator sees every client's un-noised clipped update**: the guarantee holds only against
someone who sees the aggregate alone, and needs a trusted aggregator (or secure aggregation, which this code does not do). Replacing
ONE PATIENT changes that patient's client update by up to 2C (both the old and the new clipped update can have norm C), so the
Gaussian has sensitivity 2C and the effective noise multiplier is ``z / 2``: ``central_*`` below account for that, which is the
replace-one-patient epsilon in the unit of the budgets of Act 4. (C alone is the sensitivity of adding or removing a whole
client, which is not what a patient-level budget means.) The earlier code accounted at sensitivity C, so it reported half the
privacy loss it meant. The epsilon of a round is the INCREMENT of the composed epsilon, so the amounts charged add up to the
epsilon of the run (the earlier real path charged the cumulative epsilon every round: over 10 rounds that is about 6.8 times the
epsilon of the run, ``sum(eps(r)) / eps(10)``, measured by a test).

The record-level, site-side mechanism of the dataset runs is in ``dpsgd.py``.
"""
from __future__ import annotations

import secrets

import numpy as np

from kernel.privacy import compute_epsilon_spent, compute_noise_multiplier

__all__ = ["fresh_rng", "clip", "dp_aggregate", "epsilon_after", "epsilon_increment", "noise_multiplier_for", "central_noise_multiplier",
           "central_epsilon_after", "central_epsilon_increment", "SENSITIVITY_FACTOR"]

SENSITIVITY_FACTOR = 2      # replacing one patient moves a client's clipped update by up to 2C


def fresh_rng() -> np.random.Generator:
    """A generator seeded from the operating-system random source (never a fixed seed for the real noise)."""
    return np.random.default_rng(secrets.randbits(128))


def clip(delta: np.ndarray, clip_norm: float) -> tuple:
    """``(clipped delta, was it clipped)``: the delta scaled to L2 norm at most ``clip_norm``."""
    norm = float(np.linalg.norm(delta))
    if norm <= clip_norm or norm == 0.0:
        return delta, False
    return delta * (clip_norm / norm), True


def dp_aggregate(deltas, clip_norm: float, noise_mult: float, rng=None) -> tuple:
    """``(mean delta, stats)``: clip each delta, sum, add N(0, (z C)^2) once, divide by the number of deltas.

    ``stats`` has the numbers the drawer shows: sigma, how many deltas were clipped and the mean norm before clipping.
    ``rng=None`` uses the operating-system seeded generator; tests pass their own."""
    if not deltas:
        raise ValueError("no updates to aggregate")
    rng = rng if rng is not None else fresh_rng()
    clipped, hit, norms = [], 0, []
    for d in deltas:
        norms.append(float(np.linalg.norm(d)))
        c, was = clip(np.asarray(d, dtype=np.float64), clip_norm)
        clipped.append(c)
        hit += int(was)
    sigma = float(noise_mult) * float(clip_norm)
    total = np.sum(clipped, axis=0) + rng.normal(0.0, sigma, size=clipped[0].shape)
    mean = total / len(deltas)
    return mean.astype(np.float32), {"sigma": sigma, "clipped": hit, "sites": len(deltas), "mean_norm": float(np.mean(norms))}


def noise_multiplier_for(epsilon: float, delta: float, rounds: int) -> float:
    return float(compute_noise_multiplier(epsilon=epsilon, delta=delta, rounds=rounds))


def epsilon_after(noise_mult: float, delta: float, rounds_done: int) -> float:
    """The composed epsilon after ``rounds_done`` rounds (the accountant's value)."""
    return float(compute_epsilon_spent(noise_multiplier=noise_mult, delta=delta, rounds_done=rounds_done))


def epsilon_increment(noise_mult: float, delta: float, round_n: int) -> float:
    """What round ``round_n`` (1-based) adds to the composed epsilon; the increments of rounds 1..r sum to ``epsilon_after(r)``."""
    return max(0.0, epsilon_after(noise_mult, delta, round_n) - epsilon_after(noise_mult, delta, round_n - 1))


def central_noise_multiplier(epsilon: float, delta: float, rounds: int) -> float:
    """The multiplier ``z`` on C to put in the task so that replacing one patient costs ``epsilon``: twice the plain Gaussian's."""
    return SENSITIVITY_FACTOR * noise_multiplier_for(epsilon, delta, rounds)


def central_epsilon_after(noise_mult: float, delta: float, rounds_done: int) -> float:
    """The replace-one-patient epsilon after ``rounds_done`` rounds of noise ``noise_mult * C`` on a sum with sensitivity 2C."""
    return epsilon_after(noise_mult / SENSITIVITY_FACTOR, delta, rounds_done)


def central_epsilon_increment(noise_mult: float, delta: float, round_n: int) -> float:
    return max(0.0, central_epsilon_after(noise_mult, delta, round_n) - central_epsilon_after(noise_mult, delta, round_n - 1))
