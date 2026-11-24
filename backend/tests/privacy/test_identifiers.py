"""detect_identifier_columns: header words (English and Dutch) and value shapes."""
import pytest

from src.privacy.identifiers import IdentifierHit, detect_identifier_columns


def kinds(headers, rows=()):
    return {h.column: h.kind for h in detect_identifier_columns(headers, rows)}


@pytest.mark.parametrize("header", [
    "name", "full_name", "mother_name", "Voornaam", "achternaam", "naam", "email", "E-mail", "phone",
    "telefoonnummer", "address", "adres", "straatnaam", "BSN", "ssn", "patient_id", "PatientID",
    "patient_nr", "pat_no", "MRN", "pid", "iban",
])
def test_direct_headers(header):
    assert kinds([header]) == {header: "direct"}


@pytest.mark.parametrize("header", [
    "postcode", "zip", "Postal Code", "birth_date", "BirthDate", "mother_birth_date", "dob_mother",
    "geboortedatum", "delivery_date", "delivery_dt", "age", "patient_age", "age_years", "leeftijd",
    "sex", "gender", "geslacht", "city",
])
def test_quasi_headers(header):
    assert kinds([header]) == {header: "quasi"}


@pytest.mark.parametrize("header", ["ethnicity", "religion", "hiv_status", "diagnosis", "genotype"])
def test_special_headers(header):
    assert kinds([header]) == {header: "special"}


@pytest.mark.parametrize("header", [
    "sample_id", "gene", "TP53", "hba1c_pct", "Escherichia_coli", "pfoa (ng/ml)", "bmi",
    "infant_age_days", "age_at_sampling_days", "mean_age_of_onset_group", "image",
])
def test_harmless_headers_are_not_flagged(header):
    assert kinds([header]) == {}


def test_values_reveal_hidden_identifiers():
    headers = ["c1", "c2", "c3", "c4"]
    rows = [[f"a{i}@example.org", f"{1000 + i} AB", f"{i + 1:02d}-03-1990", f"v{i}"] for i in range(10)]
    assert kinds(headers, rows) == {"c1": "direct", "c2": "quasi", "c3": "quasi"}


def test_value_rules_need_most_values_to_match():
    rows = [["a@b.nl"], ["x"], ["y"], ["z"], ["w"]]
    assert kinds(["c"], rows) == {}


def test_each_column_has_one_hit_with_a_reason():
    hits = detect_identifier_columns(["Name", "postcode"], [["Anna", "1234 AB"]])
    assert [h.column for h in hits] == ["Name", "postcode"]
    assert all(isinstance(h, IdentifierHit) and h.reason for h in hits)


def test_short_rows_do_not_crash():
    assert kinds(["a", "b"], [["x"]]) == {}


def test_kernel_facade_exports_it():
    from kernel import privacy
    assert privacy.detect_identifier_columns is detect_identifier_columns
