"""Site-side, record-level differentially private SGD, and its accounting. numpy only; no database, no torch.

**The mechanism (one hospital, one round).** The hospital takes ``steps`` local steps from the global weights. In every step each of
its patients is included in the batch independently with probability ``q`` (POISSON sampling, not shuffling: it is what the
accountant models), the gradient of every included patient is clipped to L2 norm ``clip``, the clipped gradients are summed,
Gaussian noise of standard deviation ``z * clip`` is added to the sum, and the sum is divided by the EXPECTED batch size ``q * n``
(a constant, as the accountant assumes). The hospital sends only the resulting weight change: the noise is already in it, so the
server never sees an un-noised update and only averages (post-processing). Per-example gradients are closed-form for the linear
model used here (``g_i = (x_i . w - y_i) * x_i`` with a bias); a network would need ``torch.func`` per-sample gradients or
microbatches, and is not selected: the linear model is the only one this module trains.

**The accounting.** Each hospital's dataset is disjoint from the others', so every hospital pays only its own epsilon (parallel
composition) for its own patients. Per hospital the rounds are ``rounds * steps`` compositions of the Poisson-sampled Gaussian
mechanism, accounted by the platform's Renyi-DP accountant (``dp_accounting.rdp.RdpAccountant`` with ``PoissonSampledDpEvent(q,
GaussianDpEvent(z))``; Mironov 2017, doi 10.1109/CSF.2017.11), which gives epsilon for ADD/REMOVE of one patient.

**From add/remove to replace-one (the unit of the budgets of Act 4).** Replacing a patient is removing one and adding another. If M
is (e, d)-DP under add/remove then, for datasets D and D' that differ by a replacement, with D- = D without the replaced patient,

    P[M(D) in S]  <=  e^e P[M(D-) in S] + d  <=  e^e (e^e P[M(D') in S] + d) + d  =  e^(2e) P[M(D') in S] + (1 + e^e) d.

So M is (2e, (1 + e^e) d)-DP under replace-one. (For d = 0 this is the case k = 2 of group privacy, Dwork and Roth 2014, Theorem 2.2,
doi 10.1561/0400000042; that theorem is stated there only for delta = 0, and the (e, d) form above is derived here from the
definition.) ``replace_one`` picks the add/remove delta ``d`` so that the converted delta ``(1 + e^e) d`` is at most the target, and
``calibrate_z`` finds the smallest noise multiplier whose CONVERTED epsilon is at most the target.
**Every hospital gets its own noise multiplier**, calibrated from its own number of patients (its own sampling rate ``q = batch / n``,
``calibrate_site``): the noise is added locally and the hospitals' patients are disjoint, so each hospital's converted epsilon equals
the target for its own patients (to about 1e-5 below it) and a larger hospital adds less noise. A calibration is verified (the
cumulative epsilon of every round is recomputed and must not exceed the target by more than 1e-6) and a target that cannot be met
(``z`` would exceed ``MAX_Z``) is an error, never a silent run above the target. The charged value is this
converted epsilon, not the add/remove one; the library's own replace-one accountant (the PLD accountant with
``NeighboringRelation.REPLACE_ONE``) is lower and is used only as a cross-check in the tests.

**Hyper-parameters** (``DEFAULTS``: batch 32, clip 0.5, learning rate 0.1, 10 local steps per round, 10 rounds) were chosen ONCE on the
generated demo data and are fixed: they are never tuned on a user's dataset, which is why no privacy cost is charged for choosing
them. The page offers only epsilon and the number of rounds.
"""
from __future__ import annotations

import functools
import logging
import math

import numpy as np
from kernel import fl as kfl
from dp_accounting import dp_event
from dp_accounting.rdp import rdp_privacy_accountant as rdp

__all__ = ["CalibrationError", "MIN_TRAIN_PATIENTS", "MAX_STEPS", "MAX_Z", "calibrate_site", "DEFAULTS", "sampling_rate", "SiteAccountant", "calibrate_z", "round_epsilons", "local_dpsgd", "grad_stats"]

DEFAULTS = {"rounds": 10, "local_steps": 10, "batch": 32, "clip": 0.5, "lr": 0.1, "delta": 1e-5}
MAX_Q = 0.5
MIN_TRAIN_PATIENTS = kfl.MIN_TRAIN_PATIENTS   # one number with the contract's site check; below this the sampling rate passes 0.32 and one calibration takes 4 s instead of 0.5 s (measured), and noise swamps the signal
MAX_STEPS = 400            # rounds x local steps (40 rounds of 10): the per-round epsilons take about 35 ms each, so a calibration is at most about 2 s per
                           # hospital size (measured 1.8 s at 100 patients; 100 rounds took 4 s); with 100 patients and epsilon 1 the multiplier is 58 here
MAX_Z = 100.0
TOO_BIG = "This run cannot be made private enough with the chosen epsilon, number of rounds and patients; use fewer rounds or a larger epsilon."


class CalibrationError(ValueError):
    """The noise could not be calibrated to the target epsilon; the message is a fixed plain sentence."""
logging.getLogger("absl").setLevel(logging.ERROR)     # the library warns when it drops a Renyi order that did not converge (safe: epsilon only grows)


def sampling_rate(n_patients: int, batch: int) -> float:
    """Poisson sampling probability of one patient per step: the batch over the patients, at most one half."""
    return min(float(batch) / max(int(n_patients), 1), MAX_Q)


class SiteAccountant:
    """The Renyi-DP accountant of one hospital: ``advance(steps)`` composes more sampled-Gaussian steps."""

    def __init__(self, q: float, z: float):
        self.q, self.z, self.steps = float(q), float(z), 0
        self._acc = rdp.RdpAccountant()

    def advance(self, steps: int) -> None:
        if steps > 0:
            self._acc.compose(dp_event.PoissonSampledDpEvent(self.q, dp_event.GaussianDpEvent(self.z)), int(steps))
            self.steps += int(steps)

    def add_remove(self, delta: float) -> float:
        """epsilon for ADD/REMOVE of one patient at ``delta``."""
        return float(self._acc.get_epsilon(delta)) if self.steps else 0.0

    def replace_one(self, delta_target: float):
        """``(epsilon_replace, epsilon_add_remove, delta_add_remove)`` with ``epsilon_replace = 2 * epsilon_add_remove`` and
        ``(1 + e^epsilon_add_remove) * delta_add_remove <= delta_target`` (the derivation is in the module docstring)."""
        if not self.steps:
            return 0.0, 0.0, delta_target
        e = self.add_remove(delta_target / 2.0)
        for _ in range(60):
            d = delta_target / (1.0 + math.exp(e))
            e_now = self.add_remove(d)
            if (1.0 + math.exp(e_now)) * d <= delta_target * (1.0 + 1e-9) or e_now <= e:
                return 2.0 * e_now, e_now, d
            e = e_now
        raise RuntimeError("the add/remove to replace-one conversion did not settle")


def _within(target_epsilon, q, steps, delta, z):
    """True when the CONVERTED epsilon after ``steps`` steps at noise multiplier ``z`` is at most the target. A conversion that overflows or
    does not settle means the epsilon is too large (never 'fine')."""
    try:
        acc = SiteAccountant(q, z)
        acc.advance(steps)
        return acc.replace_one(delta)[0] <= target_epsilon
    except (OverflowError, RuntimeError, ValueError, ArithmeticError):
        return False


@functools.lru_cache(maxsize=256)
def calibrate_z(target_epsilon: float, q: float, steps: int, delta: float) -> float:
    """The smallest noise multiplier (to 5 digits) whose CONVERTED replace-one epsilon after ``steps`` steps is at most the target.
    Raises ``CalibrationError`` when even ``MAX_Z`` does not reach the target."""
    lo, hi = 0.3, MAX_Z
    if not _within(target_epsilon, q, steps, delta, hi):
        raise CalibrationError(TOO_BIG)
    for _ in range(20):
        mid = math.sqrt(lo * hi)
        if _within(target_epsilon, q, steps, delta, mid):
            hi = mid
        else:
            lo = mid
    return hi


@functools.lru_cache(maxsize=512)
def _calibrate_site(n: int, batch: int, rounds: int, local_steps: int, epsilon: float, delta: float):
    if rounds * local_steps > MAX_STEPS or rounds < 1 or local_steps < 1:
        raise CalibrationError(TOO_BIG)
    if n < MIN_TRAIN_PATIENTS:
        raise CalibrationError(f"A site needs at least {MIN_TRAIN_PATIENTS} training patients to take part.")
    q = sampling_rate(n, batch)
    z = calibrate_z(float(epsilon), q, rounds * local_steps, float(delta))
    cum = _round_epsilons(z, q, rounds, local_steps, float(delta))
    if max(cum) > epsilon + 1e-6:                                    # never run above the target, silently
        raise CalibrationError(TOO_BIG)
    return z, q, cum


def calibrate_site(n_patients: int, batch: int, rounds: int, local_steps: int, epsilon: float, delta: float):
    """``(z, q, cumulative)`` for one hospital with ``n_patients`` training patients: its own noise multiplier, sampling rate and the
    converted epsilon after every round (the last is at most the target and within about 1e-5 of it). Cached by
    (n, batch, rounds, local steps, epsilon, delta); verified; raises ``CalibrationError`` with a fixed sentence."""
    z, q, cum = _calibrate_site(int(n_patients), int(batch), int(rounds), int(local_steps), float(epsilon), float(delta))
    return z, q, list(cum)


@functools.lru_cache(maxsize=256)
def _round_epsilons(z: float, q: float, rounds: int, steps: int, delta: float) -> tuple:
    acc, out = SiteAccountant(q, z), []
    for _ in range(rounds):
        acc.advance(steps)
        out.append(acc.replace_one(delta)[0])
    return tuple(out)


def round_epsilons(z: float, q: float, rounds: int, steps: int, delta: float) -> list:
    """The converted replace-one epsilon of one hospital after round 1, 2, ..., ``rounds`` (cumulative)."""
    return list(_round_epsilons(float(z), float(q), int(rounds), int(steps), float(delta)))


def grad_stats(X, y, w, clip):
    """Per-example gradients of 0.5 * squared error of the linear model ``w`` (last entry: the bias), and their norms."""
    Xa = np.hstack([X, np.ones((len(y), 1))])
    g = (Xa @ w - y)[:, None] * Xa
    return g, np.linalg.norm(g, axis=1)


def local_dpsgd(w, X, y, *, steps: int, q: float, z: float, clip: float, lr: float, rng):
    """One hospital's local training: ``(new weights, stats)``. ``stats`` has the share of per-example gradients that were clipped."""
    w = np.array(w, dtype=np.float64)
    n = len(y)
    denominator = max(q * n, 1.0)
    clipped = seen = 0
    for _ in range(steps):
        mask = rng.random(n) < q                                  # Poisson sampling: each patient independently with probability q
        if mask.any():
            g, norms = grad_stats(X[mask], y[mask], w, clip)
            scale = np.minimum(1.0, clip / np.maximum(norms, 1e-12))
            clipped += int((norms > clip).sum())
            seen += len(norms)
            total = (g * scale[:, None]).sum(axis=0)
        else:
            total = np.zeros_like(w)
        total = total + rng.normal(0.0, z * clip, size=w.shape)
        w = w - lr * total / denominator
    return w, {"clipped_share": clipped / seen if seen else 0.0}
