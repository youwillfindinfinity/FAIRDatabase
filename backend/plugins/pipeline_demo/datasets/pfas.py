"""Three Rivers PFAS Consortium: 3 hospitals x 400 mother-child pairs plus 1 held-back hospital.

Built-in problems (design 7.1): PFAS reported in ng/mL, ug/L and nmol/L; messy headers; mixed date
formats; some negative concentrations; fake names, patient numbers, birth dates, postcodes and delivery
dates; the infant gut Shannon index at 12 months.
"""
from __future__ import annotations

import math
import random
from datetime import date, timedelta

import numpy as np

from . import vocab
from .model import GeneratedDataset, Site, SiteRef

SEED = 20261124
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

DATE_FORMATS = {
    "dmy": lambda d: f"{d.day:02d}-{d.month:02d}-{d.year}",
    "ymd_slash": lambda d: f"{d.year}/{d.month:02d}/{d.day:02d}",
    "ymd": lambda d: f"{d.year}-{d.month:02d}-{d.day:02d}",
    "d_mon_y": lambda d: f"{d.day:02d} {MONTHS[d.month - 1]} {d.year}",
}

# keys: name birth pc deliv pfoa pfos unit bmi sh  (unit only where the hospital has a unit column)
HOSPITALS = (
    dict(name="St. Elara Hospital", role="main", n=400, prefix="SE", patient_col="patient_nr",
         columns=("mother_name", "mother_birth_date", "postcode", "delivery_date",
                  "pfoa (ng/ml)", "pfos (ng/ml)", "mother_bmi", "infant_shannon_12m"),
         keys=("name", "birth", "pc", "deliv", "pfoa", "pfos", "bmi", "sh"),
         unit="ng/ml", formats=("dmy",)),
    dict(name="Ridgeway Medical Centre", role="main", n=400, prefix="RW", patient_col="PatientID",
         columns=("mother_name", "dob_mother", "zip", "delivery_dt", "PFOA_serum", "PFOS_serum",
                  "conc_unit", "bmi", "shannon_12m"),
         keys=("name", "birth", "pc", "deliv", "pfoa", "pfos", "unit", "bmi", "sh"),
         unit="ug/l", formats=("ymd_slash",)),
    dict(name="Harbourview Clinic", role="main", n=400, prefix="HV", patient_col="pat_no",
         columns=("Name", "BirthDate", "Postcode", "DeliveryDate", "PFOA nmol/L", "PFOS nmol/L",
                  "BMI", "shannon_index_12mo"),
         keys=("name", "birth", "pc", "deliv", "pfoa", "pfos", "bmi", "sh"),
         unit="nmol/l", formats=("dmy", "ymd_slash", "d_mon_y")),
    dict(name="Northgate Hospital", role="held_back", n=150, prefix="NG", patient_col="patient_nr",
         columns=("mother_name", "mother_birth_date", "postcode", "delivery_date",
                  "PFOA_ngml", "PFOS_ngml", "mother_bmi", "infant_shannon_12m"),
         keys=("name", "birth", "pc", "deliv", "pfoa", "pfos", "bmi", "sh"),
         unit="ng/ml", formats=("ymd",)),
)
UNIT_LABEL = {"ug/l": "ug/L"}
# Static site table: listing the files never generates data (see generate.site_files).
SITE_REFS = tuple(SiteRef(h["name"], h["role"]) for h in HOSPITALS)


def _molar_masses():
    return {row[0]: float(row[2]) for row in vocab.read_table("pfas_chebi.tsv")}


def _site(idx, spec, mass):
    rng = np.random.default_rng([SEED, idx])
    py = random.Random(SEED * 1000 + idx)
    n = spec["n"]
    pfoa = rng.lognormal(math.log(1.8), 0.5, n)           # ng/mL
    pfos = rng.lognormal(math.log(4.5), 0.55, n)
    # SYNTHETIC ASSOCIATION: the generator makes the infant Shannon index fall with the log of the
    # mother's PFOA. It is put here on purpose for the demo and says nothing about real effects.
    shannon = np.clip(3.2 - 0.35 * np.log(pfoa / 1.8) + rng.normal(0, 0.35, n), 0.2, 5.0)
    bmi = np.clip(rng.normal(25.5, 4.2, n), 16, 48)
    birth = [date(1975, 1, 1) + timedelta(days=int(d)) for d in rng.integers(0, 10592, n)]
    deliv = [date(2024, 1, 1) + timedelta(days=int(d)) for d in rng.integers(0, 547, n)]
    for arr, count in ((pfoa, max(3, n // 60)), (pfos, max(2, n // 100))):
        arr[rng.choice(n, size=count, replace=False)] *= -1  # impossible negative concentrations
    factor = {"ng/ml": 1.0, "ug/l": 1.0, "nmol/l": 1000.0}
    pfoa_u = pfoa * factor[spec["unit"]] / (mass["PFOA"] if spec["unit"] == "nmol/l" else 1.0)
    pfos_u = pfos * factor[spec["unit"]] / (mass["PFOS"] if spec["unit"] == "nmol/l" else 1.0)
    pool = [f"{int(rng.integers(1000, 9999))} {chr(65 + int(rng.integers(0, 26)))}{chr(65 + int(rng.integers(0, 26)))}"
            for _ in range(30)]
    rows = []
    for i in range(n):
        fmt = lambda d: DATE_FORMATS[py.choice(spec["formats"])](d)
        values = {
            "name": vocab.person_name(py), "birth": fmt(birth[i]), "pc": py.choice(pool),
            "deliv": fmt(deliv[i]), "pfoa": f"{pfoa_u[i]:.3f}", "pfos": f"{pfos_u[i]:.3f}",
            "unit": UNIT_LABEL.get(spec["unit"], spec["unit"]), "bmi": f"{bmi[i]:.1f}",
            "sh": f"{shannon[i]:.3f}",
        }
        rows.append((f"{spec['prefix']}-{i + 1:05d}", *[values[k] for k in spec["keys"]]))
    return Site(spec["name"], spec["role"], spec["patient_col"], spec["columns"], tuple(rows))


def build() -> GeneratedDataset:
    mass = _molar_masses()
    return GeneratedDataset("pfas_consortium", tuple(_site(i, s, mass) for i, s in enumerate(HOSPITALS)))
