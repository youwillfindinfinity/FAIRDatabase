"""Unit parsing and conversion."""
from pathlib import Path

import pytest

from src.standardise import concepts, units

PFAS_TSV = Path(__file__).resolve().parents[2] / "plugins" / "pipeline_demo" / "datasets" / "vocab" / "pfas_chebi.tsv"


@pytest.mark.parametrize("text, code", [
    ("ng/ml", "ng/mL"), ("ng/mL", "ng/mL"), ("NG/ML", "ng/mL"), ("ug/L", "ug/L"), ("µg/L", "ug/L"),
    ("μg/l", "ug/L"), ("mcg/L", "ug/L"), ("nmol/L", "nmol/L"), (" nmol / l ", "nmol/L"),
    ("mg/L", "mg/L"), ("%", "%"), ("ppm", None), ("", None), (None, None),
])
def test_canonical_unit(text, code):
    assert units.canonical_unit(text) == code


@pytest.mark.parametrize("key, expected", [
    ("pfoangml", ("pfoa", "ng/mL")), ("pfoanmoll", ("pfoa", "nmol/L")), ("pfosugl", ("pfos", "ug/L")),
    ("pfoa", ("pfoa", None)), ("ngml", ("ngml", None)), ("bmi", ("bmi", None)),
])
def test_split_unit_suffix(key, expected):
    assert units.split_unit_suffix(key) == expected


def test_mass_units_convert_by_a_fixed_factor():
    assert units.convert(2.5, "ug/L", "ng/mL") == 2.5          # 1 ug/L is 1 ng/mL
    assert units.convert(1.0, "mg/L", "ng/mL") == 1000.0
    assert units.convert(500.0, "pg/mL", "ng/mL") == pytest.approx(0.5)
    assert units.convert(7.0, "ng/mL", "ng/mL") == 7.0


def test_molar_to_mass_uses_the_molar_mass_of_the_compound():
    # 1 nmol/L of a compound of M g/mol is M ng/L, which is M/1000 ng/mL
    assert units.convert(1.0, "nmol/L", "ng/mL", "pfoa") == pytest.approx(units.MOLAR_MASS["pfoa"] / 1000)
    assert units.convert(1.0, "nmol/L", "ng/mL", "pfos") == pytest.approx(units.MOLAR_MASS["pfos"] / 1000)
    assert units.convert(1.0, "umol/L", "ng/mL", "pfoa") == pytest.approx(units.MOLAR_MASS["pfoa"])


@pytest.mark.parametrize("key", ["pfoa", "pfos"])
def test_round_trip_between_nmol_and_ng_per_ml(key):
    there = units.convert(3.7, "ng/mL", "nmol/L", key)
    assert units.convert(there, "nmol/L", "ng/mL", key) == pytest.approx(3.7)


def test_pfoa_and_pfos_differ():
    assert units.convert(10, "nmol/L", "ng/mL", "pfoa") != units.convert(10, "nmol/L", "ng/mL", "pfos")


def test_molar_without_a_molar_mass_is_an_error():
    with pytest.raises(units.UnitError):
        units.convert(1.0, "nmol/L", "ng/mL", "bmi")
    with pytest.raises(units.UnitError):
        units.convert(1.0, "kg/m2", "ng/mL")


def test_molar_masses_and_identifiers_agree_with_the_verified_pfas_vocabulary():
    rows = {r.split("\t")[0]: r.split("\t") for r in PFAS_TSV.read_text(encoding="utf-8").splitlines()
            if r and not r.startswith("#")}
    for short, key in (("PFOA", "pfoa"), ("PFOS", "pfos")):
        assert units.MOLAR_MASS[key] == float(rows[short][2])
        assert concepts.get(key).code == rows[short][1]
