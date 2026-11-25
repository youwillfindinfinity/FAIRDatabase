"""The concept dictionary: identifiers come from the builder's file and have the right shape and
checked digits. No network, no database."""
import datetime
import re

import pytest

from src.standardise import concepts
from src.standardise.specs import SPECS

SHAPE = {
    "CHEBI": r"CHEBI:\d+", "PATO": r"PATO:\d{7}", "UBERON": r"UBERON:\d{7}",
    "NCBITaxon": r"NCBITaxon:\d+", "LOINC": r"LOINC:\d{1,7}-\d",
}


def loinc_check_digit(number: str) -> int:
    """The LOINC mod-10 check digit of the part before the hyphen."""
    digits = [int(c) for c in number][::-1]
    doubled = int("".join(map(str, digits[0::2]))) * 2
    total = sum(int(c) for c in str(doubled)) + sum(digits[1::2])
    return (10 - total % 10) % 10


def test_check_digit_function_agrees_with_known_loinc_codes():
    # codes the NLM LOINC service returned while this plan was written; they test the function only
    for code in ("4548-4", "17856-6", "17855-8", "71875-9", "4549-2", "39156-5", "2345-7", "718-7"):
        number, digit = code.split("-")
        assert loinc_check_digit(number) == int(digit)


def test_every_concept_with_an_ontology_has_an_identifier_of_the_right_shape():
    cs = concepts.concepts()
    with_ontology = [s for s in SPECS if s["ontology"]]
    assert with_ontology
    for s in with_ontology:
        c = cs[s["key"]]
        assert c.code and re.fullmatch(SHAPE[c.system], c.code), (s["key"], c.code)
        assert c.code_label.lower() == s["lookup"].lower(), (s["key"], c.code_label)
    assert {cs[s["key"]].system for s in with_ontology} == set(SHAPE)       # all five sources are used


def test_loinc_identifiers_have_a_valid_check_digit():
    loinc = [c for c in concepts.concepts().values() if c.system == "LOINC"]
    assert loinc
    for c in loinc:
        number, digit = c.code.split(":")[1].split("-")
        assert loinc_check_digit(number) == int(digit), c.code


def test_local_concepts_have_no_identifier():
    for s in SPECS:
        if not s["ontology"]:
            assert concepts.get(s["key"]).code is None


def test_identifiers_are_unique():
    codes = [c.code for c in concepts.concepts().values() if c.code]
    assert len(codes) == len(set(codes))


def test_aliases_are_lower_case_letters_and_digits_and_belong_to_one_concept():
    seen = {}
    for s in SPECS:
        for a in s["aliases"]:
            assert re.fullmatch(r"[a-z0-9]+", a), a
            assert seen.setdefault(a, s["key"]) == s["key"], a
    assert concepts.by_alias("pfoaserum") == "pfoa"
    assert concepts.by_alias("nonsense") is None


def test_specimens_exist_and_dates_use_the_given_today():
    cs = concepts.concepts()
    for c in cs.values():
        if c.specimen:
            assert cs[c.specimen].kind == "specimen"
    day = datetime.date(2030, 5, 17)
    assert concepts.concepts(day)["birth_date"].max == day
    assert concepts.concepts(day)["pfoa"].min == 0.0


def test_a_missing_identifier_file_is_reported_plainly(monkeypatch, tmp_path):
    concepts._load.cache_clear()
    monkeypatch.setattr(concepts, "ID_FILE", tmp_path / "nope.tsv")
    with pytest.raises(concepts.ConceptError, match="build_concepts"):
        concepts.concepts(datetime.date(2031, 1, 1))
    concepts._load.cache_clear()


def test_the_loinc_notice_file_exists_and_is_not_empty():
    # its words must be copied verbatim from https://loinc.org/license/ (see the plan); never written from memory
    notice = concepts.loinc_notice()
    assert notice and "LOINC" in notice


def test_a_missing_notice_file_gives_an_empty_text(monkeypatch, tmp_path):
    monkeypatch.setattr(concepts, "NOTICE_FILE", tmp_path / "nope.txt")
    assert concepts.loinc_notice() == ""


def test_each_ontology_has_a_licence_read_from_its_source():
    lic = concepts.licences()
    assert set(lic) == {"chebi", "pato", "uberon", "ncbitaxon"}
    for name, url in lic.values():
        assert name and url.startswith("http")


def test_the_credit_line_names_only_the_sources_in_use(monkeypatch):
    monkeypatch.setattr(concepts, "licences", lambda: {"chebi": ("CC BY 4.0", "https://x/by"),
                                                       "uberon": ("CC BY 3.0", "https://x/by3")})
    line = concepts.credit_line(["CHEBI", "UBERON", "LOINC", None])
    assert "ChEBI (CC BY 4.0)" in line and "UBERON (CC BY 3.0)" in line and "PATO" not in line
    assert concepts.credit_line([None]) == ""


def test_the_licence_lines_do_not_disturb_the_identifier_rows():
    assert len(concepts.concepts()) == len(SPECS) and concepts.get("pfoa").code.startswith("CHEBI:")
