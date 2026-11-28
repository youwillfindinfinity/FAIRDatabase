"""The PFAS numbers of the plan: the contract (statistics from the TRAINING rows), the encoded sites and what site-side DP-SGD does at
the fixed defaults (no database).

The generator's association (Shannon index falls with log PFOA) is the same in every hospital, so every site alone does well; the
noise a hospital adds to its own steps costs the federated model almost nothing for an 8-weight linear model; a smaller hospital
adds more noise and every hospital pays the same epsilon. If the generator changes, these fail loudly. The numbers are on the 20% of every site's rows held out BEFORE the
contract's statistics were computed."""
import sys, os

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "tests", "fl"))
from fl_helpers import SITES, encoded                               # noqa: E402
from plugins.horizontal_fl import training as T                    # noqa: E402


@pytest.fixture(scope="module")
def runs():
    out = {}
    for key, names in (("three", SITES[:3]), ("four", SITES)):
        c, sites = encoded(names)
        out[key] = (c, {eps: [T.run(sites, T.Settings(epsilon=eps), target_scale=c["target"]["std"], rng=np.random.default_rng(seed))
                              for seed in range(3)] for eps in (3.0, 10.0)})
    return out


def test_the_default_run_is_linear_charges_each_hospital_its_own_epsilon_and_takes_seconds(runs):
    c, by_eps = runs["three"]
    r = by_eps[10.0][0]
    assert c["input_dim"] == 7 and r["params"] == 8
    assert 9.9 < r["rounds"][-1]["epsilon_total"] <= 10.0 + 1e-4 and 2.9 < by_eps[3.0][0]["rounds"][-1]["epsilon_total"] <= 3.0 + 1e-4
    assert r["noise_multiplier"] == pytest.approx(1.497, abs=0.01) and by_eps[3.0][0]["noise_multiplier"] == pytest.approx(3.292, abs=0.01)
    assert r["train_rows"] == [320, 320, 320] and r["test_rows"] == 240 and r["seconds"] < 30


def test_the_lines_on_the_pfas_data_at_epsilon_3_and_10(runs):
    _, by_eps = runs["three"]
    for eps in (3.0, 10.0):
        fed = [x["final"]["federated"]["r2"] for x in by_eps[eps]]
        assert all(0.15 < v < 0.21 for v in fed)                         # measured 0.182 (default split); 0.176 +- 0.042 over four splits
    f = by_eps[10.0][0]["final"]
    assert 0.16 < f["pooled"]["r2"] < 0.21 and 0.16 < f["linear"]["r2"] < 0.21        # measured 0.182
    assert all(0.10 < a["r2"] < 0.20 for a in f["alone"]) and len(f["alone"]) == 3      # measured 0.149, 0.174, 0.160
    assert 0.33 < f["linear"]["rmse"] < 0.36 and 0.37 < f["mean_only"]["rmse"] < 0.40   # in Shannon-index units


def test_a_fourth_hospital_is_checked_against_the_same_contract_and_the_smaller_hospital_adds_more_noise_while_every_hospital_pays_the_same_epsilon(runs):
    c3, r3 = runs["three"]
    c4, r4 = runs["four"]
    assert [s["status"] for s in c4["sites"]] == ["ok"] * 4 and c4["input_dim"] == c3["input_dim"]
    fed4 = np.mean([x["final"]["federated"]["r2"] for x in r4[10.0]])
    assert 0.15 < fed4 < 0.22 and 0.17 < r4[10.0][0]["final"]["linear"]["r2"] < 0.22      # measured 0.185 and 0.196
    zs = r4[10.0][0]["noise_multipliers"]                                                  # each hospital's own noise multiplier
    assert zs[3] > zs[0] and zs[0] == pytest.approx(r3[10.0][0]["noise_multiplier"], abs=1e-6) and zs[3] == pytest.approx(3.252, abs=0.01)
    eps4 = r4[10.0][0]["site_epsilon_after_all_rounds"]
    assert all(9.99 < e <= 10.0 + 1e-6 for e in eps4)                                      # EVERY hospital pays the epsilon chosen, exactly


def test_the_noise_a_larger_epsilon_removes_is_visible_only_in_the_noise_not_in_the_score(runs):
    _, by_eps = runs["three"]
    assert by_eps[3.0][0]["rounds"][0]["sigma"] > 2 * by_eps[10.0][0]["rounds"][0]["sigma"]
    assert abs(np.mean([x["final"]["federated"]["r2"] for x in by_eps[3.0]]) - np.mean([x["final"]["federated"]["r2"] for x in by_eps[10.0]])) < 0.02
