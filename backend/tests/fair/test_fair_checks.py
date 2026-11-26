"""The 15 checks: each explicit and mapped to one sub-principle, the score, and the honest PFAS walkthrough."""
import dataclasses

import pytest

from fair_helpers import IDENT, PFAS_DICTIONARY, WALK, entry, view
from src.fair import checks, sources
from src.fair.metadata import Creator, Funding, Metadata, Related


def credit(principle, v):
    return next(r for r in checks.assess(v).results if r.principle == principle).credit


def test_there_is_one_check_per_sub_principle_in_order_and_the_weights_add_up_to_100():
    assert tuple(checks.WEIGHTS) == tuple(sources.principle_texts()) == tuple(checks.CHECKS)
    assert sum(checks.WEIGHTS.values()) == 100 and len(checks.WEIGHTS) == 15


def test_every_result_has_a_fixed_reason_and_a_hint_unless_it_earned_full_credit():
    for r in checks.assess(view()).results:
        assert r.why and (r.credit == 1 or r.hint), r.principle


def test_f1_a_local_identifier_never_earns_full_credit():
    assert credit("F1", view()) == 0.5 and credit("F1", view(identifier="")) == 0


@pytest.mark.parametrize("md, expected", [
    (None, 0), (Metadata(title="T"), 0),
    (dataclasses.replace(WALK, description="short", subjects=("a",)), 0.5),
    (WALK, 1),
])
def test_f2_rich_metadata(md, expected):
    assert credit("F2", view(md)) == expected


def test_f3_needs_metadata_and_identifier_and_f4_needs_a_title_and_subjects():
    assert credit("F3", view()) == 1 and credit("F3", view(identifier="")) == 0 and credit("F3", view(None)) == 0
    assert credit("F4", view()) == 1 and credit("F4", view(None)) == 0
    assert credit("F4", view(dataclasses.replace(WALK, subjects=()))) == 0.5


def test_a1_needs_a_configured_public_address_for_full_credit_and_a11_judges_the_protocol_only():
    assert credit("A1", view(configured=True)) == 1
    assert credit("A1", view()) == 0.5                          # the address of the request is a guess, not a promise
    assert credit("A1", view(identifier="")) == 0 and credit("A1", view(identifier="", configured=True)) == 0
    assert credit("A1", view(landing="", configured=True)) == 0     # an address nobody can build is no address
    assert credit("A1.1", view()) == 1 and credit("A1.1", view(configured=True)) == 1      # same either way
    assert credit("A1.1", view(landing="")) == 0 and credit("A1.1", view(landing="ftp://x/y")) == 0
    hint = next(r.hint for r in checks.assess(view()).results if r.principle == "A1")
    assert "FAIRDB_PUBLIC_URL" in hint and "localhost" in hint


def test_a12_open_or_a_clear_request_procedure():
    open_md = dataclasses.replace(WALK, access="open", licence="CC-BY-4.0", access_conditions="", access_contact="")
    assert credit("A1.2", view(open_md)) == 1 and credit("A1.2", view()) == 1
    weak = dataclasses.replace(WALK, access_contact="")
    assert credit("A1.2", view(weak)) == 0.5 and credit("A1.2", view(Metadata(title="T"))) == 0


def test_a2_earns_nothing_because_metadata_is_deleted_with_the_dataset_and_says_what_would_help():
    for v in (view(), view(configured=True), view(identifier=""), view(None)):
        r = next(r for r in checks.assess(v).results if r.principle == "A2")
        assert r.credit == 0
        assert r.hint == "Keeping metadata after the data is removed needs a registry such as DataCite; this local demo cannot do that."


def test_i1_i2_i3():
    assert credit("I1", view()) == 1
    assert credit("I1", view(identifier="")) == 0.5                      # concept identifiers, but no complete record
    assert credit("I1", view(dictionary=())) == 0.5                      # a complete record, but nothing maps to a concept
    assert credit("I1", view(None, dictionary=())) == 0
    assert credit("I1", view(dictionary=tuple(dict(e, code=None) for e in PFAS_DICTIONARY))) == 0.5
    unverified = tuple(dict(e, verified=False) for e in PFAS_DICTIONARY)
    assert credit("I1", view(dictionary=unverified)) == 0.5              # unverified searched terms are not vocabulary
    assert credit("I2", view()) == 1 and credit("I2", view(dictionary=())) == 0
    assert credit("I3", view()) == 0.5 and credit("I3", view(linked=False)) == 0
    related = dataclasses.replace(WALK, related=(Related("https://e.org/p", "URL", "IsDerivedFrom"),))
    assert credit("I3", view(related, linked=False)) == 1


def test_i2_counts_external_identifiers_among_non_identifier_columns_and_ignores_unverified_terms():
    one_of_six = tuple(e for e in PFAS_DICTIONARY if e["role"] == "identifier") + (
        entry("a", "a", "CHEBI:1", "ng/mL"),) + tuple(entry(c, c) for c in "bcdef")
    assert credit("I2", view(dictionary=one_of_six)) == 0
    two_of_six = one_of_six + ()
    two = tuple(dict(e, code="X:1") if e["column"] == "b" else e for e in one_of_six)
    assert credit("I2", view(dictionary=two)) == 0.5                 # 2 of 6 = 33%
    unverified = tuple(dict(e, verified=False) for e in PFAS_DICTIONARY)
    assert credit("I2", view(dictionary=unverified)) == 0            # nothing counts when no term is verified


def test_r1_counts_optional_attributes():
    assert credit("R1", view()) == 1                                   # subjects description language provenance community_standard access: 6
    bare = Metadata(title="T", publisher="P", publication_year=2025, creators=(Creator("A"),), subjects=("a",), description="d")
    assert credit("R1", view(bare)) == 0
    real = dataclasses.replace(bare, description=WALK.description, language="en",
                               provenance=WALK.provenance)               # subjects description language provenance: 4
    assert credit("R1", view(real)) == 0.5
    junk = dataclasses.replace(real, description="d" * 60, provenance="p" * 60)    # the same four, but not sentences
    assert credit("R1", view(junk)) == 0


def test_r11_standard_licence_beats_stated_conditions():
    open_md = dataclasses.replace(WALK, access="open", licence="CC0-1.0")
    assert credit("R1.1", view(open_md)) == 1 and credit("R1.1", view()) == 0.5 and credit("R1.1", view(Metadata())) == 0


def test_r12_needs_a_statement_and_recorded_processing():
    assert credit("R1.2", view()) == 1
    assert credit("R1.2", view(processed=False)) == 0.5
    assert credit("R1.2", view(dataclasses.replace(WALK, provenance="short"), processed=False)) == 0


def test_r13_units_and_standard_identifiers_from_the_dictionary():
    assert credit("R1.3", view()) == 1 and credit("R1.3", view(dictionary=())) == 0
    no_unit = tuple(dict(e, unit_ucum=None) if e["column"] == "bmi" else e for e in PFAS_DICTIONARY)
    assert credit("R1.3", view(dictionary=no_unit)) == 0.5


def test_the_score_is_the_rounded_weighted_credit_between_0_and_100():
    results = [checks.Result(p, 1, "w", "") for p in checks.WEIGHTS]
    assert checks.score_of(results) == 100
    results = [checks.Result(p, 0.5, "w", "h") for p in checks.WEIGHTS]
    assert checks.score_of(results) == 50
    assert checks.score_of([checks.Result("F1", 0.5, "w", "h")]) == 4         # 3.5 rounds half up
    assert checks.score_of([]) == 0
    assert isinstance(checks.assess(view()).score, int)


# ---- the PFAS walkthrough: honest, not gamed --------------------------------------------------------------------

def scores(**changes):
    return checks.assess(view(**changes)).score


def test_the_documented_pfas_walkthrough_scores_81_on_a_plain_install_and_84_with_a_public_address():
    a = checks.assess(view())
    assert a.score == 81 and a.score >= 80               # 80.5 points, rounded half up: a thin margin, stated in the plan
    assert scores(configured=True) == 84
    below = {r.principle: r.credit for r in a.results if r.credit < 1}
    assert below == {"F1": 0.5, "A1": 0.5, "A2": 0, "I3": 0.5, "R1.1": 0.5}      # the honest limits, each with a reason


def test_the_walkthrough_loses_every_unearned_point():
    assert scores(identifier="") == 58 and scores(dictionary=(), processed=False, linked=False) == 58


def test_the_three_quick_fields_alone_do_not_reach_80():
    quick = Metadata(title="PFAS data", subjects=("a", "b", "c"), description="d" * 60)
    assert checks.assess(view(quick, identifier="", dictionary=(), processed=False, linked=False)).score < 10


@pytest.mark.parametrize("field, junk", [
    ("description", "d" * 80), ("description", "word " * 20), ("description", "1234 5678 9012 3456 7890 1234 5678 9012"),
    ("provenance", "p" * 80), ("provenance", "same same same same same same"),
    ("access_conditions", "c" * 40), ("community_standard", "x"),
])
def test_junk_text_that_meets_the_character_count_earns_nothing_extra(field, junk):
    honest = checks.assess(view()).score
    assert checks.assess(view(dataclasses.replace(WALK, **{field: junk}))).score < honest


def test_the_word_rule_counts_distinct_words_with_letters():
    from src.fair.metadata import has_words, word_count
    assert word_count("Serum PFAS, serum pfas; (PFOA)") == 3 and word_count("12 34 56") == 0 and word_count("") == 0
    assert has_words("one two three four five", "provenance") and not has_words("one two three four", "provenance")
    assert has_words("ab cd ef gh ij kl mn op", "description") and not has_words("ab cd ef gh ij kl mn", "description")
    assert word_count("a b c d e f g h i") == 0 and word_count("x1 ab a2b 4a") == 2   # only words with 2 letters count
    assert has_words("UCUM units", "community_standard") and not has_words("UCUM", "community_standard")


def test_the_scoring_checks_word_counts_not_truth_so_eight_invented_words_would_pass():
    invented = dataclasses.replace(WALK, description="alpha bravo charlie delta echo foxtrot golf hotel indigo")
    assert credit("F2", view(invented)) == 1       # documented limit: this is a self-assessment of form, not of truth


def test_without_standardisation_the_score_stays_below_80():
    assert checks.assess(view(dictionary=(), processed=False, linked=False)).score < 80


def test_an_open_licence_scores_higher_than_a_request_procedure():
    open_md = dataclasses.replace(WALK, access="open", licence="CC-BY-4.0", access_conditions="", access_contact="")
    assert checks.assess(view(open_md)).score > checks.assess(view()).score


def test_no_combination_reaches_100_because_a_local_identifier_cannot_earn_full_credit():
    best = dataclasses.replace(WALK, access="open", licence="CC0-1.0", access_conditions="", access_contact="",
                               related=(Related("https://e.org/p", "URL", "IsDerivedFrom"),), funding=(Funding("F"),),
                               community_standard="UCUM")
    assert checks.assess(view(best)).score < 100


def test_as_json_keeps_every_check_for_the_history():
    rows = checks.assess(view()).as_json()
    assert [r["principle"] for r in rows] == list(checks.WEIGHTS) and all({"credit", "weight", "why", "hint"} <= set(r) for r in rows)
