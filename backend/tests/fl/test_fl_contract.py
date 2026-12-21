"""The training contract on the PFAS sites and on small constructed cases (no database)."""
import datetime
import json

import numpy as np
import pytest

from fl_helpers import SITES, TARGET, TODAY, contract_for, prepared, profile_of, standardised
from src.fl import contract as fc


def cell(**kw):
    base = {"column": "x", "type": "number", "unit": None, "role": "measurement", "code_set": None, "present": 40, "missing": 0}
    return dict(base, **kw)


def test_the_pfas_contract_has_the_agreed_inputs_and_leaves_out_identifiers_with_a_reason():
    c = contract_for(SITES[:3])
    assert [e["concept"] for e in c["inputs"]] == ["birth_date", "bmi", "delivery_date", "pfoa", "pfos"]
    assert {e["concept"]: e["encoding"] for e in c["inputs"]} == {"birth_date": "date_years", "bmi": "number",
        "delivery_date": "date_years", "pfoa": "number", "pfos": "number"}
    assert [e["concept"] for e in c["inputs"] if e["flag"]] == ["pfoa", "pfos"]          # negatives were set to missing in Act 2
    assert c["input_dim"] == 7 and c["output_dim"] == 1 and c["target"]["task"] == "regression"
    assert {x["concept"] for x in c["left_out"]} == {"person_name", "postcode"}
    assert all("identif" in x["reason"] for x in c["left_out"])
    assert c["target"]["concept"] == TARGET and c["metrics"] == ["rmse", "r2"]


def test_every_pfas_site_is_complete_and_the_counts_are_recorded():
    c = contract_for(SITES[:3])
    assert [s["status"] for s in c["sites"]] == ["ok", "ok", "ok"]
    assert [s["rows"] for s in c["sites"]] == [400, 400, 400] and all(s["missing_cells"] == 10 for s in c["sites"])
    assert [s["status"] for s in contract_for(SITES)["sites"]] == ["ok"] * 4 and contract_for(SITES)["sites"][3]["rows"] == 150


def test_a_concept_at_too_few_sites_is_left_out_with_the_numbers_in_the_reason():
    profiles = [profile_of(n) for n in SITES[:3]]
    for p in profiles[1:]:
        del p["concepts"]["bmi"]                                  # only 1 of 3 sites has it
    c = fc.build_contract(profiles, TARGET, today=TODAY)
    why = {x["concept"]: x["reason"] for x in c["left_out"]}
    assert "1 of 3 sites" in why["bmi"] and "80%" in why["bmi"] and "bmi" not in [e["concept"] for e in c["inputs"]]


def test_a_concept_missing_at_one_of_six_sites_is_kept_with_a_flag_and_that_site_is_imputed():
    profiles = [profile_of(n) for n in SITES]
    del profiles[3]["concepts"]["pfos"]                           # 3 of 4 sites = 75 percent: below 80
    assert "pfos" not in [e["concept"] for e in fc.build_contract(profiles, TARGET, today=TODAY)["inputs"]]
    profiles = [profile_of(n) for n in SITES] + [profile_of(SITES[0]), profile_of(SITES[1])]
    del profiles[3]["concepts"]["pfos"]                           # 5 of 6 sites = 83 percent: kept
    c = fc.build_contract(profiles, TARGET, today=TODAY)
    pfos = next(e for e in c["inputs"] if e["concept"] == "pfos")
    assert pfos["flag"] and pfos["sites"] == 5 and c["sites"][3]["status"] == "imputed" and c["sites"][3]["absent"] == 1


def test_a_site_that_cannot_supply_the_target_is_left_out_and_nothing_trains_without_any_target():
    profiles = [profile_of(n) for n in SITES[:3]]
    del profiles[1]["concepts"][TARGET]
    c = fc.build_contract(profiles, TARGET, today=TODAY)
    assert [s["status"] for s in c["sites"]] == ["ok", "left_out", "ok"] and "target" in c["sites"][1]["why"]
    with pytest.raises(fc.ContractError, match="target"):
        fc.build_contract([{"rows": 100, "concepts": {}}], TARGET)


def test_different_units_at_two_sites_stop_the_concept_with_the_standardise_advice():
    profiles = [profile_of(n) for n in SITES[:3]]
    profiles[2]["concepts"]["pfoa"] = dict(profiles[2]["concepts"]["pfoa"], unit="nmol/L")
    c = fc.build_contract(profiles, TARGET, today=TODAY)
    assert "pfoa" not in [e["concept"] for e in c["inputs"]]
    assert "different units" in next(x for x in c["left_out"] if x["concept"] == "pfoa")["reason"]


def test_the_shared_mean_and_std_come_from_the_training_rows_only_and_match_numpy():
    contract, sites = prepared(SITES[:3])
    pooled = {k: [] for k in ("bmi", "pfoa")}
    held_out = {k: [] for k in pooled}
    for site in sites:
        h = site["header"]
        for k in pooled:
            pooled[k] += [float(r[h.index(k)]) for r in site["train"] if r[h.index(k)] != ""]
            held_out[k] += [float(r[h.index(k)]) for r in site["test"] if r[h.index(k)] != ""]
    for k, vals in pooled.items():
        e = next(e for e in contract["inputs"] if e["concept"] == k)
        assert e["mean"] == pytest.approx(np.mean(vals), rel=1e-6) and e["std"] == pytest.approx(np.std(vals, ddof=1), rel=1e-6)
        everything = vals + held_out[k]
        assert e["mean"] != pytest.approx(np.mean(everything), rel=1e-12)           # the held-out rows did not leak into the scaling
    assert all(len(s["train"]) == 320 and len(s["test"]) == 80 for s in sites)
    assert {tuple(r) for r in sites[0]["train"]}.isdisjoint({tuple(r) for r in sites[0]["test"]})


def test_the_split_is_a_fixed_permutation_that_keeps_every_row_once():
    rows = [[str(i)] for i in range(50)]
    a, b = fc.holdout(rows, 0.2, 7)
    assert len(a) == 40 and len(b) == 10 and sorted(map(tuple, a + b)) == sorted(map(tuple, rows)) and (a, b) == fc.holdout(rows, 0.2, 7)
    assert fc.holdout(rows, 0.2, 8)[1] != b and fc.holdout(rows[:3], 0.2, 1)[1] == []          # fewer than 5 rows: nothing is held out


def test_the_centre_keeps_the_arithmetic_exact_where_the_one_pass_formula_is_not():
    values = [2500.0 + (i % 3) for i in range(30)]               # the pfoa centre is 2500 (the middle of 0..5000)
    header, rows = ["pfoa", TARGET], [[repr(v), str(1 + i % 4)] for i, v in enumerate(values)]
    contract = {"reference_date": "2026-11-27", "inputs": [{"concept": "pfoa", "encoding": "number", "flag": False}],
                "target": {"concept": TARGET, "task": "regression"}}
    sums = fc.site_sums(contract, header, rows)
    assert sums["pfoa"][0] == 30 and sums["pfoa"][1] == pytest.approx(sum(v - 2500.0 for v in values))
    done = fc.finalise(contract, [sums])
    assert done["inputs"][0]["std"] == pytest.approx(np.std(values, ddof=1), rel=1e-12)
    assert done["inputs"][0]["mean"] == pytest.approx(np.mean(values), rel=1e-12)
    far = [1e9 + (i % 3) for i in range(30)]
    assert abs(sum(v * v for v in far) / 30 - (sum(far) / 30) ** 2 - np.var(far)) > 1e-3     # the textbook formula is wrong here


def test_a_site_with_fewer_than_five_values_sends_no_statistics_for_the_input():
    header, rows, _ = standardised(SITES[0])
    c = contract_for(SITES[:3])
    assert "bmi" not in fc.site_sums(c, header, rows[:4]) and "bmi" in fc.site_sums(c, header, rows[:5])


def test_encoding_scales_with_the_shared_numbers_sets_missing_to_zero_with_a_flag_and_drops_rows_without_a_target():
    c = contract_for(SITES[:3])
    header, rows, _ = standardised(SITES[0])
    X, y, info = fc.encode_site(c, header, rows)
    assert X.shape == (400, 7) and len(y) == 400 and info["imputed_cells"] == 10
    miss = [i for i, r in enumerate(rows) if r[header.index("pfoa")] == ""]
    assert all(X[i, 4] == 1 and X[i, 3] == 0 for i in miss) and X[:, 4].sum() == len(miss)    # birth, bmi, delivery, pfoa, flag, pfos, flag
    rows2 = [list(r) for r in rows]
    rows2[0][header.index(TARGET)] = ""
    assert len(fc.encode_site(c, header, rows2)[1]) == 399
    assert abs(float(np.mean(y))) < 0.2 and 0.7 < float(np.std(y)) < 1.3


def test_dates_become_years_and_generalised_dates_are_read_at_their_precision():
    ref = datetime.date(2026, 1, 1)
    assert fc.to_years("2016-01-01", ref) == pytest.approx(10.0, abs=0.01)
    assert fc.to_years("2016", ref) == pytest.approx(9.5, abs=0.01)
    assert fc.to_years("1980-1984", ref) == pytest.approx(2026.0 - 1983.0, abs=0.51)
    assert fc.to_years("2016-03", ref) == pytest.approx(9.8, abs=0.1)
    assert fc.to_years("03-04-2016", ref) is None and fc.to_years("", ref) is None and fc.to_years("nonsense", ref) is None
    assert fc.to_number("35-39") == 37.0 and fc.to_number("1,5") == 1.5 and fc.to_number("nan") is None and fc.to_number(None) is None


def test_categories_get_one_slot_per_code_of_the_standard_list_not_per_value_seen_locally():
    p = {"rows": 40, "concepts": {"sex": cell(type="code", role="category", code_set=["male", "female", "unknown"]),
                                  "bmi": cell(unit="kg/m2"), TARGET: cell(unit="1")}}
    c = fc.build_contract([p, p], TARGET, today=TODAY)
    sex = next(e for e in c["inputs"] if e["concept"] == "sex")
    assert sex["codes"] == ["male", "female", "unknown"] and c["input_dim"] == 3 + 1
    header = ["sex", "bmi", TARGET]
    rows = [["female", "24", "3"], ["male", "26", "3.5"]] * 10
    X, y, _ = fc.encode_site(fc.finalise(c, [fc.site_sums(c, header, rows)] * 2), header, rows)
    assert X.shape == (20, 4) and list(X[0][1:4]) == [0, 1, 0] and list(X[1][1:4]) == [1, 0, 0]     # bmi first, then the sex slots


def test_counts_of_taxa_are_one_compositional_block_a_lone_taxon_is_left_out_and_a_relative_abundance_is_not_transformed():
    taxa = ("escherichia_coli", "bifidobacterium_longum", "bacteroides_fragilis")
    p = {"rows": 30, "concepts": {k: cell(present=30, unit="{count}") for k in taxa + (TARGET,)}}
    p["concepts"][TARGET] = cell(present=30, unit="1")
    c = fc.build_contract([p, p], TARGET, today=TODAY)
    assert [e["encoding"] for e in c["inputs"]] == ["clr"] * 3
    lone = {"rows": 30, "concepts": {"escherichia_coli": cell(present=30, unit="{count}"), TARGET: cell(present=30, unit="1")}}
    with pytest.raises(fc.ContractError, match="no concept"):
        fc.build_contract([lone, lone], TARGET, today=TODAY)
    header = list(taxa) + [TARGET]
    rows = [[str(10 + i), str(100 - i), str(5 * i), "3"] for i in range(30)]
    X, _, _ = fc.encode_site(fc.finalise(c, [fc.site_sums(c, header, rows)] * 2), header, rows)
    raw = np.log(np.array([[10 + i, 100 - i, 5 * i] for i in range(30)], dtype=float) + fc.CLR_PSEUDOCOUNT)
    assert np.allclose((raw - raw.mean(axis=1, keepdims=True)).sum(axis=1), 0) and X.shape == (30, 3) and np.isfinite(X).all()
    assert np.allclose(X.mean(axis=0), 0, atol=1e-6) and np.allclose(X.std(axis=0, ddof=1), 1, atol=0.02)
    # the pseudocount is for counts only: abundances in another unit (the dictionary's own taxa have none) are left out, with the reason
    rel = {"rows": 30, "concepts": {k: cell(present=30, unit=None) for k in taxa}}
    rel["concepts"][TARGET] = cell(present=30, unit="1")
    rel["concepts"]["bmi"] = cell(present=30, unit="kg/m2")
    c2 = fc.build_contract([rel, rel], TARGET, today=TODAY)
    assert [e["concept"] for e in c2["inputs"]] == ["bmi"]
    assert all("not in a count unit" in x["reason"] for x in c2["left_out"] if x["concept"] in taxa) and len(c2["left_out"]) == 3


def test_nothing_in_common_gives_the_vertical_advice_and_a_target_that_is_text_is_refused():
    only_target = {"rows": 30, "concepts": {TARGET: cell(unit="1", present=30)}}
    with pytest.raises(fc.ContractError, match="vertical"):
        fc.build_contract([only_target] * 2, TARGET)
    bad = {"rows": 30, "concepts": {"person_name": cell(type="text", role="identifier", present=30)}}
    with pytest.raises(fc.ContractError, match="number or a coded"):
        fc.build_contract([bad, bad], "person_name")


def test_the_contract_is_plain_json_and_the_tip_names_standardising():
    c = contract_for(SITES[:3])
    assert json.loads(json.dumps(c)) == c
    assert "Standardise" in fc.STANDARDISE_TIP and "columns" in fc.STANDARDISE_TIP


def test_columns_that_were_not_mapped_to_a_standard_term_are_listed_as_left_out_with_that_reason():
    p = profile_of(SITES[0])
    p["unmapped"] = ["lab_notes", "ward"]
    left = {x["concept"]: x["reason"] for x in fc.build_contract([p, profile_of(SITES[1])], TARGET, today=TODAY)["left_out"]}
    assert left["lab_notes"] == left["ward"] == "not mapped to a standard term"
    header, rows, dictionary = standardised(SITES[0])
    dictionary = dictionary + [{"column": "ward", "concept": None, "type": "text", "role": "other", "unit_ucum": None, "code_set": None}]
    prof = fc.profile(dictionary, set(header) | {"ward"}, {}, len(rows))
    assert prof["unmapped"] == ["ward"] and "person_name" not in prof["unmapped"]          # an identifier is reported as an identifier


def test_a_site_that_cannot_supply_the_target_is_not_counted_in_the_share_nor_in_the_sums():
    profiles = [profile_of(n) for n in SITES[:3]]
    profiles[2]["concepts"].pop(TARGET)                          # site 3 has no target at all
    del profiles[2]["concepts"]["bmi"]                           # and it has no bmi either: without it bmi is at 2 of 2 eligible sites
    c = fc.build_contract(profiles, TARGET, today=TODAY)
    bmi = next(e for e in c["inputs"] if e["concept"] == "bmi")
    assert bmi["sites"] == 2 and bmi["flag"] is False                    # present at every eligible site (2 of 2), not 2 of 3: no flag
    assert [s["status"] for s in c["sites"]] == ["ok", "ok", "left_out"]
    contract, sites = prepared(SITES[:3])
    seen = []
    orig = fc.site_sums
    try:
        fc.site_sums = lambda con, h, rows: seen.append(len(rows)) or orig(con, h, rows)
        sd = [dict(s) for s in sites]
        for s in sd:
            s.pop("train", None), s.pop("test", None)
        sd[1]["dictionary"] = [e for e in sd[1]["dictionary"] if e["concept"] != TARGET]
        fc.build_from_sites(sd, TARGET, today=TODAY)
    finally:
        fc.site_sums = orig
    assert seen == [320, 320]                                    # the site without the target sent nothing


def test_a_target_in_another_unit_or_of_another_type_leaves_the_site_out_with_a_reason():
    mmol = profile_of(SITES[0])
    mmol["concepts"]["pfoa"] = dict(mmol["concepts"]["pfoa"], unit="mmol/L")
    c = fc.build_contract([profile_of(SITES[1]), profile_of(SITES[2]), mmol], "pfoa", today=TODAY)
    assert [s["status"] for s in c["sites"]] == ["ok", "ok", "left_out"] and "another unit" in c["sites"][2]["why"] and "mmol/L" in c["sites"][2]["why"]
    text = profile_of(SITES[0])
    text["concepts"][TARGET] = dict(text["concepts"][TARGET], type="text")
    c2 = fc.build_contract([profile_of(SITES[1]), profile_of(SITES[2]), text], TARGET, today=TODAY)
    assert [s["status"] for s in c2["sites"]] == ["ok", "ok", "left_out"] and "different kind" in c2["sites"][2]["why"]
    assert fc.check_site(c2, profile_of(SITES[2]))["status"] == "ok"


def test_the_drawer_json_has_names_encodings_and_statuses_but_none_of_the_shared_statistics():
    c = contract_for(SITES[:3])
    text = fc.drawer_json(c)
    d = json.loads(text)
    assert [e["concept"] for e in d["inputs"]] == ["birth_date", "bmi", "delivery_date", "pfoa", "pfos"]
    assert all(not ({"mean", "std", "n"} & set(e)) for e in d["inputs"]) and not ({"mean", "std"} & set(d["target"]))
    assert [s["status"] for s in d["sites"]] == ["ok"] * 3 and {x["concept"] for x in d["left_out"]} == {"person_name", "postcode"}
    assert c["inputs"][1]["mean"] is not None                    # the card's contract keeps them
    h, rows, _ = standardised(SITES[0])
    for r in rows[:30]:
        assert r[h.index("person_name")] not in text and r[h.index("postcode")] not in text


def _sites_with(rows_kept, blank_targets=0):
    from fl_helpers import site_dicts
    sites = site_dicts(SITES[:3])
    s = sites[2]
    s["rows"] = s["rows"][:rows_kept]
    if blank_targets:
        j = s["header"].index(TARGET)
        for r in s["rows"][:blank_targets]:
            r[j] = ""
    return sites


def test_a_site_that_has_enough_rows_but_too_few_to_train_on_is_not_usable_with_a_plain_reason():
    # 120 rows pass the contract's first check (at least 20 with a target) but 20% are held out: 96 training patients, under 100
    contract, sites = fc.build_from_sites(_sites_with(120), TARGET, today=TODAY)
    assert [s["status"] for s in contract["sites"]] == ["ok", "ok", "too_small"]
    assert contract["sites"][2]["why"] == "fewer than 100 patients to train on"
    assert fc.training_patients(contract, sites[2]["header"], sites[2]["train"]) == 96


def test_rows_without_a_target_do_not_count_toward_the_training_patients_and_the_count_is_the_one_encoding_keeps():
    sites = _sites_with(160, blank_targets=70)                  # 128 training rows, about 72 of them with a target
    contract, sites = fc.build_from_sites(sites, TARGET, today=TODAY)
    n = fc.training_patients(contract, sites[2]["header"], sites[2]["train"])
    X, y, info = fc.encode_site(contract, sites[2]["header"], sites[2]["train"])
    assert n == len(y) == info["used"] < len(sites[2]["train"])
    assert contract["sites"][2]["status"] == "too_small" and n < fc.MIN_TRAIN_PATIENTS <= len(sites[2]["train"])
    assert fc.MIN_TRAIN_PATIENTS == 100
    from plugins.horizontal_fl import dpsgd
    assert dpsgd.MIN_TRAIN_PATIENTS is fc.MIN_TRAIN_PATIENTS or dpsgd.MIN_TRAIN_PATIENTS == fc.MIN_TRAIN_PATIENTS
