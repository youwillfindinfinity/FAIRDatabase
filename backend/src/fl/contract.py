"""The training contract: how every site turns its own standardised columns into the same model input. Pure: no
database, no Flask, no torch.

A model can only be averaged across sites when every site feeds it the same inputs in the same order and the same
scale. The contract is therefore built from agreed standard **concepts** (``pfoa``, ``bmi``, ...), never from raw
column names, in three steps that move only counts and sums, never rows:

1. ``profile``: each site says which concepts it has and how many values are missing (a profile has counts only).
2. ``build_contract``: concepts present at enough sites (default 80 percent) become inputs; every other concept is left
   out with a plain reason. Identifiers are always left out. Numbers and dates are scaled with a shared mean and standard
   deviation, categories get one slot per code of the standard code list (not per value seen locally), and abundances of
   several taxa are transformed as compositional data (centred log-ratio, Aitchison 1982; Gloor et al. 2017).
3. ``site_sums`` and ``finalise``: each site sends only the count, the sum and the sum of squares of each numeric input,
   taken around a PUBLIC centre (the middle of the concept's plausible range): the textbook one-pass formula loses digits when the
   mean is far from the centre it is taken around (Chan, Golub and LeVeque 1983), so the centre helps when the data sit near the
   middle of their plausible range and costs a little when they do not (PFOA: a range of 0 to 5000 and values near 2 lose about nine
   of sixteen digits, a relative error near 1e-9 in the standard deviation, which does not matter here).
   The coordinator adds them up. A site with fewer than ``MIN_GROUP`` values of an input sends nothing for it, so a sum can
   never be one person's value.

The shared mean and standard deviation are computed on each site's TRAINING rows only (``holdout`` splits the rows first, with a
fixed permutation), so nothing about the held-out rows used to score the models leaks into the scaling. A site that cannot supply the
target (or supplies it in another unit or type) is left out and counts neither in the sums nor in the share of sites a concept needs.

IMPORTANT: these statistics are exact. They are not covered by the differential-privacy budget of the training; in a real
deployment they would go through secure aggregation. The page says so.

References (checked online): Aitchison 1982, J. R. Stat. Soc. B 44(2):139-160, doi 10.1111/j.2517-6161.1982.tb01195.x;
Gloor et al. 2017, Front. Microbiol. 8, doi 10.3389/fmicb.2017.02224; Chan, Golub, LeVeque 1983, The American
Statistician 37(3):242-247, doi 10.1080/00031305.1983.10483115.
"""
from __future__ import annotations

import datetime
import math
import re

import numpy as np

from src.standardise import concepts as concept_dictionary
from src.standardise.values import parse_date, parse_number

__all__ = ["MIN_SHARE", "MIN_GROUP", "MIN_ROWS", "MIN_TRAIN_PATIENTS", "training_patients", "CLR_PSEUDOCOUNT", "COUNT_UNITS", "STANDARDISE_TIP", "ContractError", "profile",
           "build_contract", "site_sums", "finalise", "check_site", "encode_site", "to_number", "to_years", "holdout",
           "drawer_json", "site_profile", "build_from_sites", "HOLDOUT", "SPLIT_SEED"]

MIN_SHARE = 0.8             # a concept must be present at this share of the sites to become an input
MIN_GROUP = 5               # fewer values than this at a site: that site sends no statistics for the input
MIN_TRAIN_PATIENTS = 100  # training rows with a target a site needs after the hold-out (the DP-SGD noise would swamp the signal below it)
MIN_ROWS = 20               # a site needs this many patients with a target to take part
CLR_PSEUDOCOUNT = 0.5       # added to every COUNT before the log, so that a zero count has a log
COUNT_UNITS = ("{count}", "{reads}")   # an abundance is transformed only when it is a count; relative abundances need another transform
MAX_SLOTS = 400
STANDARDISE_TIP = ("Standardise the datasets first. Federated learning averages models across sites, which only works when "
                   "every site's columns mean the same thing in the same unit; standardising gives every column a standard "
                   "term and unit, so the columns can be matched.")


class ContractError(ValueError):
    """The contract cannot be built; the message is a fixed plain sentence."""


_BAND = re.compile(r"^(-?\d+)\s*-\s*(-?\d+)$")
_YEAR = re.compile(r"^(\d{4})$")
_YEAR_MONTH = re.compile(r"^(\d{4})-(\d{2})$")


def to_number(text):
    """A float from a stored cell, a band such as ``35-39`` (its middle) or None when it is missing or unreadable."""
    s = "" if text is None else str(text).strip()
    if not s:
        return None
    try:
        x = parse_number(s)
    except ValueError:
        m = _BAND.match(s)
        if not m:
            return None
        x = (int(m[1]) + int(m[2])) / 2.0
    return x if math.isfinite(x) else None


def _decimal_year(d):
    return d.year + (d.timetuple().tm_yday - 0.5) / (366.0 if d.year % 4 == 0 else 365.0)


def to_years(text, reference):
    """Years from the date in ``text`` to ``reference`` (a ``datetime.date``): exact dates, ``YYYY-MM``, ``YYYY`` (the
    middle of the year) and bands such as ``1980-1984`` (the middle of the band, both years counted) are read; else None."""
    s = "" if text is None else str(text).strip()
    if not s:
        return None
    year = None
    m = _YEAR.match(s)
    if m:
        year = int(m[1]) + 0.5
    else:
        m = _YEAR_MONTH.match(s)
        if m and 1 <= int(m[2]) <= 12:
            year = int(m[1]) + (int(m[2]) - 0.5) / 12.0
        else:
            m = _BAND.match(s)
            if m and len(m[1]) == 4 and len(m[2]) == 4:
                year = (int(m[1]) + int(m[2]) + 1) / 2.0
    if year is None:
        try:
            year = _decimal_year(parse_date(s)[0])
        except ValueError:                      # includes AmbiguousDate: no safe reading, so no value
            return None
    return _decimal_year(reference) - year


# ---- step 1: what each site has ---------------------------------------------------------------------------------

def profile(dictionary, columns_present, missing_counts, n_rows):
    """A site's profile: ``{"rows": n, "concepts": {concept: {"column", "type", "unit", "role", "code_set", "present", "missing"}}}``.

    ``dictionary`` is the site's data dictionary (a list of entries as ``pipeline.apply`` writes them), ``columns_present``
    the columns the table really has (a protected copy may have dropped some) and ``missing_counts`` the number of empty
    or unreadable cells per column. Counts only: no value."""
    out, unmapped = {}, []
    for e in dictionary:
        c, col = e.get("concept"), e.get("column")
        if col in columns_present and e.get("role") != "identifier" and (not c or c == "custom") and col not in unmapped:
            unmapped.append(col)                  # a column name is not a value; the page says which columns were not mapped
        if not c or c in out or col not in columns_present:
            continue
        out[c] = {"column": col, "type": e.get("type"), "unit": e.get("unit_ucum"), "role": e.get("role"),
                  "code_set": list(e["code_set"]) if e.get("code_set") else None,
                  "present": int(n_rows) - int(missing_counts.get(col, 0)), "missing": int(missing_counts.get(col, 0))}
    return {"rows": int(n_rows), "concepts": out, "unmapped": unmapped}


def holdout(rows, fraction, seed):
    """``(train rows, test rows)``: a fixed random permutation of the site's rows (a fifth held out by default). Both the shared
    statistics and the training use the train rows only; the test rows only score the models."""
    order = np.random.default_rng(seed).permutation(len(rows))
    n_test = max(1, int(round(len(rows) * fraction))) if len(rows) >= 5 else 0
    return [rows[i] for i in order[n_test:]], [rows[i] for i in order[:n_test]]


def _left(concept, reason):
    return {"concept": concept, "reason": reason}


def _kind_of(concept):
    c = concept_dictionary.get(concept)
    return c.kind if c else None


def build_contract(profiles, target, labels=None, min_share=MIN_SHARE, today=None):
    """The contract from the sites' profiles (a list, one per site, in site order).

    ``target`` is the concept to predict. Sites that cannot supply it (absent, too few patients, another unit or type than the
    first site that can) are left out: they count neither in the share of sites a concept needs nor in the shared statistics.
    Raises ContractError with a fixed sentence when nothing can be trained."""
    if not profiles:
        raise ContractError("Choose at least one dataset.")
    today = today or datetime.date.today()
    labels = labels or [f"Site {i + 1}" for i in range(len(profiles))]
    ref = next((p["concepts"][target] for p in profiles if target in p["concepts"] and p["concepts"][target]["present"] >= MIN_ROWS), None)
    if ref is None:
        raise ContractError("No site has enough patients with the target you chose; choose another target.")
    if ref["type"] == "number":
        task = "regression"
    elif ref["type"] == "code" and ref["code_set"] and len(ref["code_set"]) >= 2:
        task = "classification"
    else:
        raise ContractError("The target must be a number or a coded category.")
    t_ref = {"type": ref["type"], "unit": ref["unit"]}
    eligible = [p for p in profiles if _supplies(p, target, t_ref)]
    n_sites = len(eligible)
    names = sorted({c for p in eligible for c in p["concepts"]})
    inputs, left_out = [], []
    for col in dict.fromkeys(c for p in eligible for c in p.get("unmapped", [])):
        left_out.append(_left(col, "not mapped to a standard term"))
    for c in names:
        if c == target:
            continue
        have = [p["concepts"][c] for p in eligible if c in p["concepts"]]
        first = have[0]
        kind = _kind_of(c)
        if first["role"] == "identifier" or kind in ("identifier", "unit", "specimen"):
            left_out.append(_left(c, "identifies people or is not a measurement (identifiers are always left out)"))
            continue
        if first["type"] in ("text", "identifier", None) or first["role"] == "other":
            left_out.append(_left(c, "no standard type: standardise the column first"))
            continue
        units = {h["unit"] for h in have}
        if len(units) > 1:
            left_out.append(_left(c, "the sites use different units (" + ", ".join(sorted(map(str, units))) + "): standardise the units"))
            continue
        share = len(have) / n_sites
        if share < min_share:
            left_out.append(_left(c, f"present at {len(have)} of {n_sites} sites ({share:.0%}); needs {min_share:.0%}"))
            continue
        entry = {"concept": c, "sites": len(have), "unit": first["unit"],
                 "flag": bool(len(have) < n_sites or any(h["missing"] > 0 for h in have))}
        if kind == "taxon":
            if first["unit"] not in COUNT_UNITS:
                left_out.append(_left(c, "an abundance is only transformed as a count; this one is not in a count unit"))
                continue
            entry["encoding"] = "clr"
        elif first["type"] == "number":
            entry["encoding"] = "number"
        elif first["type"] == "date":
            entry["encoding"] = "date_years"
        elif first["type"] == "code" and first["code_set"]:
            entry["encoding"] = "category"
            entry["codes"] = list(dict.fromkeys(x for h in have for x in (h["code_set"] or [])))
        else:
            left_out.append(_left(c, "no standard code list for this category"))
            continue
        inputs.append(entry)
    taxa = [e for e in inputs if e["encoding"] == "clr"]
    if len(taxa) == 1:                           # one abundance alone is not a composition
        inputs.remove(taxa[0])
        left_out.append(_left(taxa[0]["concept"], "one abundance alone is not compositional data: it needs at least one more taxon"))
    if not inputs:
        raise ContractError("The sites share no concept to use as an input. If they hold the same people with different "
                            "columns, vertical federated learning may fit.")
    slots = sum(_width(e) for e in inputs)
    if slots > MAX_SLOTS:
        raise ContractError(f"The contract would have {slots} input slots; at most {MAX_SLOTS} are supported here.")
    contract = {
        "version": 1, "reference_date": today.isoformat(), "min_share": min_share, "min_group": MIN_GROUP,
        "target": {"concept": target, "task": task, "type": ref["type"], "unit": ref["unit"],
                   "codes": ref["code_set"] if task == "classification" else None, "mean": None, "std": None},
        "metrics": ["rmse", "r2"] if task == "regression" else ["accuracy", "auc"],
        "inputs": inputs, "left_out": left_out, "input_dim": slots,
        "output_dim": 1 if task == "regression" else len(ref["code_set"]), "sites": [],
        "statistics": "exact counts, sums and sums of squares of the training rows; not covered by the privacy budget",
    }
    contract["sites"] = [check_site(contract, p, labels[i]) for i, p in enumerate(profiles)]
    return contract


def _supplies(prof, target, t_ref):
    t = prof["concepts"].get(target)
    return bool(t and t["present"] >= MIN_ROWS and t["type"] == t_ref["type"] and t["unit"] == t_ref["unit"])


def _width(e):
    n = {"number": 1, "date_years": 1, "clr": 1, "category": len(e.get("codes", ()))}[e["encoding"]]
    return n + (1 if e["flag"] else 0)


def check_site(contract, prof, label="Site"):
    """The site's status against the contract: ``ok`` (complete), ``imputed`` (a concept is missing and replaced by the shared
    mean with a missing-flag) or ``left_out`` (it cannot supply the target: absent, too few patients with it, another type or
    another unit than the contract's). ``build_from_sites`` adds a fourth status, ``too_small``: a site that passes this check but has
    fewer than ``MIN_TRAIN_PATIENTS`` training rows with a target once the hold-out is taken (it cannot be trained on)."""
    tc = contract["target"]
    t = prof["concepts"].get(tc["concept"])
    absent = [e["concept"] for e in contract["inputs"] if e["concept"] not in prof["concepts"]]
    missing_cells = sum(prof["concepts"][e["concept"]]["missing"] for e in contract["inputs"] if e["concept"] in prof["concepts"])
    if t is None:
        status, why = "left_out", "cannot supply the target"
    elif t["type"] != tc.get("type", t["type"]):
        status, why = "left_out", "the target is a different kind of value than in the contract"
    elif t["unit"] != tc.get("unit", t["unit"]):
        status, why = "left_out", f"the target is in another unit ({t['unit']}; the contract uses {tc['unit']}): standardise the units"
    elif t["present"] < MIN_ROWS:
        status, why = "left_out", "too few patients with a target"
    elif absent:
        status, why = "imputed", f"{len(absent)} concept(s) missing, replaced by the shared mean with a missing-flag"
    else:
        status, why = "ok", "complete"
    return {"label": label, "status": status, "why": why, "rows": prof["rows"], "absent": len(absent),
            "absent_concepts": absent, "missing_cells": int(missing_cells), "target_values": int(t["present"]) if t else 0}


def drawer_json(contract) -> str:
    """The contract as JSON for the drawer: concept names, encodings, units, flags, reasons and the status of every site, WITHOUT
    the shared means, standard deviations and counts (those are statistics of the data, shown on the card to the owner)."""
    import json
    c = json.loads(json.dumps(contract))
    for e in c["inputs"]:
        for k in ("mean", "std", "n"):
            e.pop(k, None)
    for k in ("mean", "std"):
        c["target"].pop(k, None)
    return json.dumps(c, sort_keys=True)


# ---- step 2: the shared statistics --------------------------------------------------------------------------------

def _centre(concept, encoding):
    """A PUBLIC centre to take sums around: the middle of the concept's plausible range, else 0."""
    c = concept_dictionary.get(concept)
    if encoding == "date_years":
        return 0.0
    if c and isinstance(c.min, (int, float)) and isinstance(c.max, (int, float)):
        return (c.min + c.max) / 2.0
    return 0.0


def _numeric_columns(contract, header, rows):
    """``{concept: [float or None per row]}`` of the numeric-like inputs plus the target, from a site table."""
    pos = {c: i for i, c in enumerate(header)}
    ref = datetime.date.fromisoformat(contract["reference_date"])
    out = {}
    for e in contract["inputs"]:
        j = pos.get(e["concept"])
        if e["encoding"] == "number":
            out[e["concept"]] = [None if j is None else to_number(r[j]) for r in rows]
        elif e["encoding"] == "date_years":
            out[e["concept"]] = [None if j is None else to_years(r[j], ref) for r in rows]
    t = contract["target"]
    if t["task"] == "regression":
        j = pos.get(t["concept"])
        out[t["concept"]] = [None if j is None else to_number(r[j]) for r in rows]
    return out


def _clr(rows, header, taxa):
    """Centred log-ratio of the taxa columns, one vector per site row (None when a taxon is missing)."""
    pos = {c: i for i, c in enumerate(header)}
    out = []
    for r in rows:
        vals = [to_number(r[pos[t]]) if t in pos else None for t in taxa]
        if any(v is None or v < 0 for v in vals):
            out.append(None)
            continue
        logs = np.log(np.asarray(vals, dtype=float) + CLR_PSEUDOCOUNT)
        out.append(logs - logs.mean())
    return out


def site_sums(contract, header, rows):
    """What one site sends for the shared mean and standard deviation: ``{slot: [count, sum, sum of squares]}`` around the
    public centre. A slot with fewer than ``MIN_GROUP`` values is left out of the answer."""
    sums = {}
    cols = _numeric_columns(contract, header, rows)
    for e in contract["inputs"]:
        if e["encoding"] in ("number", "date_years"):
            v = np.array([x for x in cols[e["concept"]] if x is not None], dtype=float) - _centre(e["concept"], e["encoding"])
            if v.size >= MIN_GROUP:
                sums[e["concept"]] = [int(v.size), float(v.sum()), float((v ** 2).sum())]
    taxa = [e["concept"] for e in contract["inputs"] if e["encoding"] == "clr"]
    if taxa:
        clr = [x for x in _clr(rows, header, taxa) if x is not None]
        if len(clr) >= MIN_GROUP:
            arr = np.vstack(clr)
            for k, t in enumerate(taxa):
                sums[t] = [int(arr.shape[0]), float(arr[:, k].sum()), float((arr[:, k] ** 2).sum())]
    t = contract["target"]
    if t["task"] == "regression":
        v = np.array([x for x in cols[t["concept"]] if x is not None], dtype=float) - _centre(t["concept"], "number")
        if v.size >= MIN_GROUP:
            sums["__target__"] = [int(v.size), float(v.sum()), float((v ** 2).sum())]
    return sums


def finalise(contract, all_sums):
    """The contract with the shared mean and standard deviation of every numeric slot, from the sites' sums."""
    done = dict(contract, inputs=[dict(e) for e in contract["inputs"]], target=dict(contract["target"]))

    def pooled(key, centre):
        n = sum(s[key][0] for s in all_sums if key in s)
        if n < MIN_GROUP:
            return None
        m = sum(s[key][1] for s in all_sums if key in s) / n
        var = max(sum(s[key][2] for s in all_sums if key in s) / n - m * m, 0.0) * n / max(n - 1, 1)
        return {"mean": centre + m, "std": math.sqrt(var) if var > 1e-12 else 1.0, "n": n}

    for e in done["inputs"]:
        if e["encoding"] in ("number", "date_years", "clr"):
            st = pooled(e["concept"], 0.0 if e["encoding"] == "clr" else _centre(e["concept"], e["encoding"]))
            if st is None:
                raise ContractError("Too few values to scale an input without exposing a person: at least 5 values are needed.")
            e.update(mean=st["mean"], std=st["std"], n=st["n"])
    if done["target"]["task"] == "regression":
        st = pooled("__target__", _centre(done["target"]["concept"], "number"))
        if st is None:
            raise ContractError("Too few values of the target to scale it without exposing a person.")
        done["target"].update(mean=st["mean"], std=st["std"])
    return done


# ---- step 3: encoding ---------------------------------------------------------------------------------------------

def encode_site(contract, header, rows):
    """``(X, y, info)`` for one site. ``X`` has ``contract["input_dim"]`` columns in the contract's order; a missing value is
    the shared mean (0 after scaling) with 1 in the concept's missing-flag. Rows without a target are dropped.

    ``y`` is the scaled target (regression) or the class index (classification); ``info`` has the counts."""
    pos = {c: i for i, c in enumerate(header)}
    cols = _numeric_columns(contract, header, rows)
    taxa = [e["concept"] for e in contract["inputs"] if e["encoding"] == "clr"]
    clr = _clr(rows, header, taxa) if taxa else None
    n = len(rows)
    blocks, imputed = [], 0
    for e in contract["inputs"]:
        c = e["concept"]
        width = _width(e)
        block = np.zeros((n, width), dtype=np.float32)
        flag_at = width - 1 if e["flag"] else None
        if e["encoding"] in ("number", "date_years"):
            for i, v in enumerate(cols[c]):
                if v is None:
                    if flag_at is not None:
                        block[i, flag_at] = 1.0
                    imputed += 1
                else:
                    block[i, 0] = (v - e["mean"]) / e["std"]
        elif e["encoding"] == "clr":
            k = taxa.index(c)
            for i, v in enumerate(clr):
                if v is None:
                    if flag_at is not None:
                        block[i, flag_at] = 1.0
                    imputed += 1
                else:
                    block[i, 0] = (v[k] - e["mean"]) / e["std"]
        else:
            j = pos.get(c)
            for i, r in enumerate(rows):
                cell = None if j is None else str(r[j]).strip().lower()
                if cell in e["codes"]:
                    block[i, e["codes"].index(cell)] = 1.0
                else:
                    if flag_at is not None:
                        block[i, flag_at] = 1.0
                    imputed += 1
        blocks.append(block)
    X = np.hstack(blocks) if blocks else np.zeros((n, 0), dtype=np.float32)
    keep, y = _target_values(contract, header, rows)
    t = contract["target"]
    if t["task"] == "regression":
        y = [(v - t["mean"]) / t["std"] for v in y]
    return X[keep], np.asarray(y, dtype=np.float32), {"rows": n, "used": len(keep), "imputed_cells": int(imputed)}


def _target_values(contract, header, rows):
    """``(positions, values)`` of the rows that have a target value: the number (regression, unscaled) or the class index."""
    t = contract["target"]
    pos = {c: i for i, c in enumerate(header)}
    j = pos.get(t["concept"])
    keep, y = [], []
    for i, r in enumerate(rows):
        if j is None:
            break
        if t["task"] == "regression":
            v = to_number(r[j])
            if v is not None:
                keep.append(i)
                y.append(v)
        else:
            cell = str(r[j]).strip().lower()
            if cell in t["codes"]:
                keep.append(i)
                y.append(t["codes"].index(cell))
    return keep, y


def training_patients(contract, header, train_rows) -> int:
    """The number of patients a site trains on: its training rows that have a target value, the same rows ``encode_site`` keeps.
    The one count behind both the contract's site status and the refusal at launch."""
    return len(_target_values(contract, header, train_rows)[0])


HOLDOUT = 0.2             # the share of every site's rows held out to score the models (split BEFORE any statistic is computed)
SPLIT_SEED = 20261127


def site_profile(site):
    """The counts-only profile of one resolved site (header, rows, dictionary)."""
    header, rows = site["header"], site["rows"]
    missing = {c: sum(1 for r in rows if not str(r[i]).strip()) for i, c in enumerate(header)}
    return profile(site["dictionary"], set(header), missing, len(rows))


def build_from_sites(sites, target, labels=None, today=None, fraction=HOLDOUT, seed=SPLIT_SEED):
    """``(contract, sites)`` from resolved (or partitioned) sites: profiles, contract, the sites' sums, shared scaling.

    Every site's rows are split first (``contract.holdout``, a fixed permutation): the shared statistics are computed on the
    TRAINING rows of the sites that can take part (a site that is left out sends nothing), and each site dict gains ``train`` and
    ``test`` (the held-out rows that only score the models)."""
    names = labels or [s["label"] for s in sites]
    contract = build_contract([site_profile(s) for s in sites], target, labels=names, today=today)
    for i, s in enumerate(sites):
        s["train"], s["test"] = holdout(s["rows"], fraction, seed + i)
    for s, c in zip(sites, contract["sites"]):
        # The contract's own check counts all rows with a target; training uses only the training rows (after the hold-out) that
        # have one. A site that passes the first and not the second would be refused when the run starts, so it is not usable. Its sums
        # still enter the shared statistics below (they are computed from its own training rows, as before), so a contract of only
        # such sites still builds and says why each is not usable.
        if c["status"] != "left_out" and training_patients(contract, s["header"], s["train"]) < MIN_TRAIN_PATIENTS:
            c["status"], c["why"] = "too_small", f"fewer than {MIN_TRAIN_PATIENTS} patients to train on"
    sums = [site_sums(contract, s["header"], s["train"]) for s, c in zip(sites, contract["sites"]) if c["status"] != "left_out"]
    return finalise(contract, sums), sites
