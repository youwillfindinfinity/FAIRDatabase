"""Column-to-concept suggestions from names alone."""
import pytest

from src.standardise import headers


@pytest.mark.parametrize("name, concept, how, unit", [
    ("pfoangml", "pfoa", "unit-in-header", "ng/mL"),         # 'pfoa (ng/ml)' as the upload stores it
    ("PFOAnmolL", "pfoa", "unit-in-header", "nmol/L"),       # 'PFOA nmol/L'
    ("PFOA_serum", "pfoa", "alias", None),
    ("PFOS_ngml", "pfos", "unit-in-header", "ng/mL"),
    ("conc_unit", "unit_column", "alias", None),
    ("gender", "sex", "alias", None),
    ("hba1c", "hba1c", "alias", None),
    ("dob_mother", "birth_date", "alias", None),
    ("delivery_dt", "delivery_date", "alias", None),
    ("zip", "postcode", "alias", None),
    ("E_coli", "escherichia_coli", "alias", None),
])
def test_known_headers(name, concept, how, unit):
    s = headers.suggest_column(name)
    assert (s.concept, s.how, s.unit) == (concept, how, unit)


def test_a_close_spelling_is_suggested_as_similar():
    s = headers.suggest_column("Escherichia_colii")
    assert s.concept == "escherichia_coli" and s.how == "similar"


@pytest.mark.parametrize("name", ["xyzzy", "", "___", "ab", "banana_count"])
def test_unknown_headers_get_nothing(name):
    assert headers.suggest_column(name) is None


def test_a_concept_is_suggested_for_one_column_only():
    out = headers.suggest_columns(["pfoa_serum", "pfoa_ngml", "bmi"])
    assert list(out) == ["pfoa_serum", "bmi"]


def test_header_key():
    assert headers.header_key("PFOA nmol/L") == "pfoanmoll"
    assert headers.header_key("mother_birth_date") == "motherbirthdate"
