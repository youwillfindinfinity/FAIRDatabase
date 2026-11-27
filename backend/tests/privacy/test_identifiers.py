"""detect_identifier_columns: header words (English and Dutch) and value shapes."""
import pytest

from src.privacy.identifiers import IdentifierHit, detect_identifier_columns


def kinds(headers, rows=()):
    return {h.column: h.kind for h in detect_identifier_columns(headers, rows)}


@pytest.mark.parametrize("header", [
    "name", "full_name", "person_name", "mother_name", "Voornaam", "achternaam", "naam", "email", "E-mail", "phone",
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


@pytest.mark.parametrize("header", [
    "gene_name", "species_name", "taxon_name", "sample_name", "file_name", "hospital_name", "site_name",
    "metabolite_name", "mail_flag", "GeneName", "dataset_name",
])
def test_names_of_things_are_not_flagged(header):
    assert kinds([header]) == {}


@pytest.mark.parametrize("header", [
    "dateofbirth", "birthdate", "DateOfBirth", "huisnummer",
])
def test_run_together_quasi_headers(header):
    assert kinds([header]) == {header: "quasi"}


@pytest.mark.parametrize("header", [
    "lastname", "firstname", "fullname", "emailaddress", "patientcode", "patientid", "subject_id", "subjectid",
    "bsn", "burgerservicenummer", "patiëntnummer", "telefoon", "phone", "telefoonnummer", "voornaam",
    "achternaam", "meisjesnaam", "roepnaam", "given_name", "family name", "maiden_name", "patient_name",
    "partner_name", "child_name", "father_name", "e_mail_adres", "mail", "e-mail",
])
def test_run_together_and_person_name_headers_are_direct(header):
    assert kinds([header]) == {header: "direct"}


def test_non_string_values_do_not_raise():
    rows = [[None, 3, 2.5], [b"x", float("nan"), True]]
    assert kinds(["a", "b", "c"], rows) == {}


def test_timestamp_values_are_dates():
    rows = [[f"2024-03-{i + 1:02d} 10:00:00"] for i in range(10)]
    assert kinds(["c"], rows) == {"c": "quasi"}
    rows = [[f"2024-03-{i + 1:02d}T10:00:00Z"] for i in range(10)]
    assert kinds(["c"], rows) == {"c": "quasi"}


def test_pfas_site_headers_keep_their_hits():
    heads = {
        "a": ["patient_nr", "mother_name", "mother_birth_date", "postcode", "delivery_date", "pfoa (ng/ml)"],
        "b": ["PatientID", "mother_name", "dob_mother", "zip", "delivery_dt", "PFOA_serum"],
        "c": ["pat_no", "Name", "BirthDate", "Postcode", "DeliveryDate", "pfoa_ug_l"],
    }
    expect = {"a": ["patient_nr", "mother_name", "mother_birth_date", "postcode", "delivery_date"],
              "b": ["PatientID", "mother_name", "dob_mother", "zip", "delivery_dt"],
              "c": ["pat_no", "Name", "BirthDate", "Postcode", "DeliveryDate"]}
    for k, h in heads.items():
        assert [x.column for x in detect_identifier_columns(h, [])] == expect[k]


@pytest.mark.parametrize("header", [
    "patientnaam", "name_of_patient", "middle_name", "parentname", "doctor_name", "gp_name", "huisarts",
    "physician_name", "huisartsnaam", "artsnaam", "initials", "patient_initials", "voorletters",
    "sofinummer", "dossiernummer", "ziekenhuisnummer", "hospital_number", "case_number", "nhs_number",
    "nhsnumber", "national_id", "insurance_number", "participant_id", "donor_id", "record_id", "study_id",
    "pt_id", "subj_id", "ptid", "user_id", "ip", "ipaddress", "ip_address", "gsm", "fax", "tel1", "phone1",
])
def test_more_direct_headers(header):
    assert kinds([header]) == {header: "direct"}


@pytest.mark.parametrize("header", [
    "yob", "latitude", "longitude", "lat", "lon", "visit_date", "sampling_date", "discharge_date",
    "admission_date",
])
def test_more_quasi_headers(header):
    assert kinds([header]) == {header: "quasi"}


@pytest.mark.parametrize("header", [
    "sample_id", "birth_weight", "birth_mode", "cell_death", "sex_ratio", "zip_file", "gene_name",
    "taxon_name", "latency", "lonely", "flat", "ipsilateral", "recorded_by", "studyarm",
])
def test_more_negatives(header):
    assert kinds([header]) == {}


@pytest.mark.parametrize("value", ["1000bp", "2000 ng", "5 mg", "12kb", "1000 mg", "3000 kb", "2500ml"])
def test_unit_like_values_are_not_postcodes(value):
    assert kinds(["c"], [[value]] * 10) == {}


@pytest.mark.parametrize("value", ["3.4.21", "1.2.3", "10.1.5", "12/5/21", "2.7.11"])
def test_ec_numbers_and_versions_are_not_dates(value):
    assert kinds(["c"], [[value]] * 10) == {}


@pytest.mark.parametrize("value", ["01.03.1990", "1/3/1990", "2024-03-01", "2024/3/1", "31-12-2005"])
def test_real_dates_still_count(value):
    assert kinds(["c"], [[value]] * 10) == {"c": "quasi"}


def test_dutch_postcodes_still_count():
    assert kinds(["c"], [["1234 AB"], ["5678CD"]] * 5) == {"c": "quasi"}


def test_bytes_headers_are_decoded():
    hits = detect_identifier_columns([b"name", b"gene_name"], [])
    assert [(h.column, h.kind) for h in hits] == [("name", "direct")]
