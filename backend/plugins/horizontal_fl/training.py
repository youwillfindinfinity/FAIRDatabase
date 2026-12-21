"""Federated training of one LINEAR model across hospitals with site-side DP-SGD, and the comparison lines. numpy only.

``run`` takes each hospital's encoded rows (from the training contract: ``X, y`` to train on and ``Xt, yt`` held out to score) and
trains:

* **federated**: every round each hospital takes ``local_steps`` steps of DP-SGD on its own patients (``dpsgd.local_dpsgd``:
  Poisson sampling, per-example clipping, noise added at the hospital) and sends its weight change; the server only averages;
* **pooled** (a simulation-only reference: in a real consortium nobody could pool the rows): the same number of steps of plain SGD
  on all training rows together, with no clipping and no noise;
* **alone**: for every hospital the same number of plain SGD steps on its own rows only (no noise is needed when nothing leaves);
* **linear**: ordinary least squares (ridge 1e-6) on the pooled rows, and the error of predicting the mean.

All are scored on the same held-out rows (in a real deployment each hospital would score its own hold-out and send the score).
A round hands its numbers to ``on_round`` as it finishes; ``on_round("charge", ...)`` comes BEFORE the round is kept, with the
epsilon of the round for EVERY hospital (each pays its own), and the caller may stop the run (a privacy budget ran out) by returning
False: the round is then discarded. Only regression is trained here: other stories need classification lines, AUC and charts.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from . import dp_round, dpsgd

__all__ = ["Settings", "SiteData", "run", "metrics", "plan"]


@dataclass
class Settings:
    rounds: int = dpsgd.DEFAULTS["rounds"]
    local_steps: int = dpsgd.DEFAULTS["local_steps"]
    batch: int = dpsgd.DEFAULTS["batch"]
    clip: float = dpsgd.DEFAULTS["clip"]
    lr: float = dpsgd.DEFAULTS["lr"]
    epsilon: float = 10.0          # the replace-one epsilon of EACH hospital for its own patients, after all rounds
    delta: float = dpsgd.DEFAULTS["delta"]


@dataclass
class SiteData:
    label: str
    X: np.ndarray
    y: np.ndarray
    Xt: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))
    yt: np.ndarray = field(default_factory=lambda: np.zeros(0))


def metrics(w, X, y, scale=1.0):
    """RMSE (in the target's own unit when ``scale`` is its standard deviation) and R^2 of the linear model ``w`` (last entry: bias)."""
    if len(y) == 0:
        return {}
    pred = X @ w[:-1] + w[-1]
    res = float(np.sum((y - pred) ** 2))
    tot = float(np.sum((y - np.mean(y)) ** 2))
    return {"rmse": float(np.sqrt(res / len(y)) * scale), "r2": float(1.0 - res / tot) if tot > 0 else 0.0, "loss": res / len(y)}


def _sgd(w, X, y, steps, batch, lr, rng):
    """Plain mini-batch SGD (a reference with no clipping and no noise): sampled like the private runs, so only the privacy differs."""
    w = np.array(w, dtype=np.float64)
    q = dpsgd.sampling_rate(len(y), batch)
    for _ in range(steps):
        mask = rng.random(len(y)) < q
        if mask.any():
            g, _n = dpsgd.grad_stats(X[mask], y[mask], w, 0.0)
            w = w - lr * g.sum(axis=0) / max(q * len(y), 1.0)
    return w


def _ols(X, y):
    A = np.hstack([X, np.ones((len(X), 1))]).astype(np.float64)
    return np.linalg.solve(A.T @ A + 1e-6 * np.eye(A.shape[1]), A.T @ y.astype(np.float64))


def plan(train_counts, s: Settings) -> dict:
    """What a run will cost, before it starts: for EVERY hospital its own sampling rate, its own noise multiplier (calibrated from its own
    number of patients so that its converted replace-one epsilon after all rounds equals the target) and its converted epsilon after
    every round (cumulative). Each hospital's chain is charged its own increments. Raises ``dpsgd.CalibrationError`` (a fixed sentence)
    when a hospital is too small, the run too long or the target cannot be met. Calibration takes about half a second per distinct
    hospital size (cached), so it runs in the background job, not in a request."""
    zs, qs, cumulative = [], [], []
    for n in train_counts:
        z, q, cum = dpsgd.calibrate_site(n, s.batch, s.rounds, s.local_steps, s.epsilon, s.delta)
        zs.append(z), qs.append(q), cumulative.append(cum)
    return {"zs": zs, "qs": qs, "cumulative": cumulative}


def run(sites, s: Settings, target_scale: float = 1.0, on_round=None, rng=None, plan_=None):
    """Train and compare. Returns a dict with ``rounds`` (one entry per kept round), ``final`` (federated, pooled, alone, linear,
    mean_only), ``stopped`` (None or ``budget``), ``noise_multiplier`` (the largest of the hospitals', ``noise_multipliers`` has each),
    the settings, and the final ``weights``."""
    rng = rng if rng is not None else dp_round.fresh_rng()
    dim = sites[0].X.shape[1]
    test_X = np.vstack([x.Xt for x in sites])
    test_y = np.concatenate([x.yt for x in sites])
    steps_total = s.rounds * s.local_steps
    pl = plan_ or plan([len(x.y) for x in sites], s)
    zs, qs, cumulative = pl["zs"], pl["qs"], pl["cumulative"]
    w = np.zeros(dim + 1)
    out = {"rounds": [], "stopped": None, "noise_multiplier": max(zs), "noise_multipliers": list(zs), "settings": s.__dict__.copy(), "params": int(w.size),
           "sites": [x.label for x in sites], "test_rows": int(len(test_y)), "train_rows": [int(len(x.y)) for x in sites],
           "site_epsilon_after_all_rounds": [c[-1] for c in cumulative]}
    started = time.time()
    for r in range(1, s.rounds + 1):
        amounts = [c[r - 1] - (c[r - 2] if r > 1 else 0.0) for c in cumulative]
        totals = [c[r - 1] for c in cumulative]
        # every hospital's chain is charged its own epsilon BEFORE the round is kept: a refusal discards the round
        charged = None
        if on_round is not None:
            charged = on_round("charge", {"round": r, "amounts": amounts, "epsilon_round": max(amounts), "epsilon_total": max(totals)})
            if charged is False:
                out["stopped"] = "budget"
                break
        # the caller may answer with what the chains were actually charged (hospitals that share one chain pay less than the sum of
        # their own amounts): that is what the round reports
        actual = {k: float(charged[k]) for k in ("epsilon_round", "epsilon_total") if isinstance(charged, dict) and k in charged}
        deltas, share = [], []
        for x, q, z in zip(sites, qs, zs):
            lw, st = dpsgd.local_dpsgd(w, x.X, x.y, steps=s.local_steps, q=q, z=z, clip=s.clip, lr=s.lr, rng=rng)
            deltas.append(lw - w)
            share.append(st["clipped_share"])
        w = w + np.mean(deltas, axis=0)                           # the server only averages what the hospitals sent
        entry = {"round": r, "epsilon_round": max(amounts), "epsilon_total": max(totals), "site_epsilons": totals,
                 "noise_multiplier": max(zs), "noise_multiplier_min": min(zs), "noise_multipliers": list(zs), "clip_norm": s.clip,
                 "sigma": max(zs) * s.clip, "sigma_min": min(zs) * s.clip, "batch": s.batch, "local_steps": s.local_steps,
                 "sampling_rate": max(qs), "clipped_share": float(np.mean(share)), "sites": len(sites),
                 "seconds": time.time() - started, **metrics(w, test_X, test_y, target_scale)}
        entry.update(actual)
        out["rounds"].append(entry)
        if on_round is not None:
            on_round("round", dict(entry, weights=w.tolist()))      # the weights go to the store only, never into the kept entry
    out["weights"] = w
    pooled_X = np.vstack([x.X for x in sites])
    pooled_y = np.concatenate([x.y for x in sites])
    final = {"federated": out["rounds"][-1] if out["rounds"] else None, "alone": []}
    final["pooled"] = metrics(_sgd(np.zeros(dim + 1), pooled_X, pooled_y, steps_total, s.batch * len(sites), s.lr, rng), test_X, test_y, target_scale)
    for x in sites:
        final["alone"].append({"label": x.label, "rows": int(len(x.y)),
                               **metrics(_sgd(np.zeros(dim + 1), x.X, x.y, steps_total, s.batch, s.lr, rng), test_X, test_y, target_scale)})
    final["linear"] = metrics(_ols(pooled_X, pooled_y), test_X, test_y, target_scale)
    final["mean_only"] = {"rmse": float(np.sqrt(np.mean((test_y - np.mean(pooled_y)) ** 2)) * target_scale), "r2": 0.0}
    out["final"] = final
    out["seconds"] = time.time() - started
    return out
