"""Federated site-side DP-SGD training with the comparison lines, on synthetic arrays (no database)."""
import numpy as np
import pytest

from plugins.horizontal_fl import dpsgd, training as T


def make_sites(n_sites=3, rows=400, dim=4, seed=0, noise=0.3):
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(dim)
    sites = []
    for i in range(n_sites):
        X = rng.standard_normal((rows, dim))
        y = X @ w + rng.normal(0, noise, rows)
        cut = int(rows * 0.8)
        sites.append(T.SiteData(f"Site {i + 1}", X[:cut], y[:cut], X[cut:], y[cut:]))
    return sites


def test_a_run_charges_every_site_before_keeping_a_round_writes_it_and_reports_the_lines():
    seen = []

    def on_round(kind, e):
        seen.append((kind, e["round"], "weights" in e, len(e.get("amounts", e.get("site_epsilons", [])))))
    s = T.Settings()
    r = T.run(make_sites(), s, on_round=on_round, rng=np.random.default_rng(1))
    assert seen == [(k, i, k == "round", 3) for i in range(1, 11) for k in ("charge", "round")]
    assert len(r["rounds"]) == 10 and r["stopped"] is None and not any("weights" in x for x in r["rounds"])
    f = r["final"]
    assert set(f) >= {"federated", "pooled", "alone", "linear", "mean_only"} and len(f["alone"]) == 3
    assert f["linear"]["r2"] > 0.8 and f["pooled"]["r2"] > 0.8 and f["federated"]["r2"] > 0.5
    e = r["rounds"]
    assert e[-1]["epsilon_total"] <= 10.0 + 1e-6 and sum(x["epsilon_round"] for x in e) == pytest.approx(e[-1]["epsilon_total"], rel=1e-9)
    assert e[0]["sigma"] == pytest.approx(e[0]["noise_multiplier"] * e[0]["clip_norm"]) and e[0]["batch"] == 32 and e[0]["sampling_rate"] == pytest.approx(0.1)
    assert r["site_epsilon_after_all_rounds"] == [pytest.approx(e[-1]["epsilon_total"])] * 3


def test_each_site_gets_its_own_noise_and_is_charged_its_own_increments_which_add_up_to_the_same_epsilon():
    small = make_sites(1, 400)[0]
    rng = np.random.default_rng(9)
    X = rng.standard_normal((3200, 4))
    big = T.SiteData("big", X[:2560], X[:2560, 0], X[2560:], X[2560:, 0])
    amounts = []
    T.run([small, big], T.Settings(), on_round=lambda k, e: amounts.append(e["amounts"]) if k == "charge" else None,
          rng=np.random.default_rng(2))
    assert len(amounts) == 10 and all(a[0] > 0 and a[1] > 0 for a in amounts)
    totals = [sum(a[i] for a in amounts) for i in (0, 1)]
    assert all(9.99 < t <= 10.0 + 1e-6 for t in totals)                                  # each pays the epsilon chosen, never more
    r = T.run([small, big], T.Settings(), rng=np.random.default_rng(2))
    assert r["noise_multipliers"][1] < r["noise_multipliers"][0] and r["noise_multiplier"] == max(r["noise_multipliers"])   # the larger adds less noise


def test_a_refused_charge_discards_the_round_and_stops_the_run():
    calls = []

    def on_round(kind, e):
        calls.append((kind, e["round"]))
        if kind == "charge" and e["round"] == 3:
            return False
    r = T.run(make_sites(), T.Settings(), on_round=on_round, rng=np.random.default_rng(2))
    assert r["stopped"] == "budget" and len(r["rounds"]) == 2 and ("round", 3) not in calls and r["final"]["federated"]["round"] == 2


def test_the_plan_is_known_before_the_run_and_the_run_uses_it():
    s = T.Settings()
    pl = T.plan([320, 320, 320], s)
    assert pl["zs"] == pytest.approx([1.497] * 3, abs=0.01) and pl["qs"] == [0.1] * 3 and all(c[-1] <= 10.0 for c in pl["cumulative"])
    r = T.run(make_sites(), s, plan_=pl, rng=np.random.default_rng(3))
    assert r["noise_multipliers"] == pl["zs"] and r["rounds"][0]["noise_multiplier_min"] == min(pl["zs"])
    with pytest.raises(dpsgd.CalibrationError):
        T.plan([99], s)                                                                  # below the minimum site size: a fixed sentence


def test_the_server_only_averages_what_the_sites_send(monkeypatch):
    sent = []
    real = dpsgd.local_dpsgd

    def spy(w, X, y, **kw):
        out = real(w, X, y, **kw)
        sent.append(out[0] - np.asarray(w))
        return out
    monkeypatch.setattr(dpsgd, "local_dpsgd", spy)
    r = T.run(make_sites(), T.Settings(rounds=1), rng=np.random.default_rng(4))
    assert len(sent) == 3 and np.allclose(r["weights"], np.mean(sent, axis=0))        # no server-side clipping or noise on top


def test_more_hospitals_steady_the_result():
    def spread(n_sites):
        out = [T.run(make_sites(n_sites, 400, seed=1), T.Settings(), rng=np.random.default_rng(seed))["final"]["federated"]["r2"]
               for seed in range(6)]
        return float(np.mean(out)), float(np.std(out))
    (m3, s3), (m6, s6) = spread(3), spread(6)
    assert m6 >= m3 - 0.05 and s6 <= s3 + 0.05


def test_a_run_is_fast_enough_for_a_page():
    r = T.run(make_sites(), T.Settings(), rng=np.random.default_rng(3))
    assert r["seconds"] < 10 and len(r["rounds"]) == 10
