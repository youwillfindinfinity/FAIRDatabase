"""The standardising engine: mapping rules, units, value checks, decisions, report, dictionary."""
import copy
import datetime

import pytest

from src.standardise import pipeline
from src.standardise.pipeline import CUSTOM, Mapping

TODAY = datetime.date(2026, 11, 25)


def run(header, rows, mappings, decisions=None, today=TODAY, patient="pid"):
    analysis = pipeline.analyse(header, rows, mappings, today)
    if decisions is None:
        return analysis
    return pipeline.apply(analysis, mappings, decisions, patient_column=patient, today=today)


def test_header_unit_converts_to_the_target_unit_and_renames_to_the_concept_key():
    header, rows = ["PFOAnmolL", "note"], [["2.415", "a"], ["4.83", "b"]]
    out = run(header, rows, [Mapping("PFOAnmolL", "pfoa", "nmol/L")], {})
    assert out.header == ["pfoa", "note"]
    assert float(out.rows[0][0]) == pytest.approx(2.415 * 414.06 / 1000, rel=1e-4)
    assert out.converted_values == 2 and out.rescaled_values == 2
    assert out.report["columns"][0]["target_unit"] == "ng/mL"


def test_label_only_conversion_counts_as_converted_but_not_rescaled():
    out = run(["pfoa"], [["1.5"], ["2.5"]], [Mapping("pfoa", "pfoa", "ug/L")], {})
    assert out.rows == [["1.5"], ["2.5"]] and out.converted_values == 2 and out.rescaled_values == 0


def test_a_target_unit_value_is_not_counted():
    out = run(["pfoa"], [["1.5"]], [Mapping("pfoa", "pfoa", "ng/mL")], {})
    assert out.converted_values == 0


def test_unit_column_is_read_per_row_and_removed():
    header = ["PFOA_serum", "conc_unit"]
    rows = [["1.0", "ug/L"], ["2.415", "nmol/L"], ["3.0", "ng/ml"]]
    out = run(header, rows, [Mapping("PFOA_serum", "pfoa"), Mapping("conc_unit", "unit_column")], {})
    assert out.header == ["pfoa"]
    assert [float(r[0]) for r in out.rows] == pytest.approx([1.0, 2.415 * 0.41406, 3.0], rel=1e-4)
    assert out.converted_values == 2
    assert out.report["columns"][1]["action"] == "removed"


def test_a_missing_unit_must_be_chosen_first():
    analysis = run(["pfoa"], [["1.0"]], [Mapping("pfoa", "pfoa")])
    assert analysis.columns[0].unit_missing
    with pytest.raises(pipeline.UnitNeeded) as err:
        pipeline.apply(analysis, [Mapping("pfoa", "pfoa")], {}, today=TODAY)
    assert err.value.columns == ["pfoa"]


def test_an_unknown_unit_in_a_unit_column_is_a_problem_group():
    analysis = run(["pfoa", "u"], [["1.0", "ppm"], ["2.0", "ng/mL"]],
                   [Mapping("pfoa", "pfoa"), Mapping("u", "unit_column")])
    group = analysis.groups[("pfoa", "unknown_unit")]
    assert group.count == 1 and group.examples == ["ppm"]


def test_negative_concentrations_are_one_group_with_counts_and_examples():
    rows = [["1.0"], ["-0.5"], ["-2"], ["3"]]
    analysis = run(["pfoa"], rows, [Mapping("pfoa", "pfoa", "ng/mL")])
    g = analysis.groups[("pfoa", "negative")]
    assert (g.count, g.rows, g.key) == (2, {1, 2}, "pfoa:negative")


def test_each_decision_does_what_it_says():
    rows = [["1.0", "x"], ["-0.5", "y"], ["-2", "z"]]
    m = [Mapping("pfoa", "pfoa", "ng/mL")]
    missing = run(["pfoa", "n"], rows, m, {"pfoa:negative": "missing"})
    assert missing.rows == [["1.0", "x"], [None, "y"], [None, "z"]]       # NULL, and the text as written elsewhere
    assert missing.report["values_set_missing"] == 2
    drop = run(["pfoa", "n"], rows, m, {"pfoa:negative": "drop"})
    assert drop.rows == [["1.0", "x"]] and drop.kept == [0] and drop.report["rows_dropped"] == 2
    keep = run(["pfoa", "n"], rows, m, {"pfoa:negative": "keep"})
    assert keep.rows == [["1.0", "x"], ["-0.5", "y"], ["-2", "z"]]
    assert keep.resolved == 2 and keep.report["issues"] == [
        {"column": "pfoa", "kind": "negative", "count": 2, "action": "keep"}]


def test_every_problem_needs_a_decision():
    analysis = run(["pfoa"], [["-1"]], [Mapping("pfoa", "pfoa", "ng/mL")])
    with pytest.raises(pipeline.UndecidedIssues):
        pipeline.apply(analysis, [Mapping("pfoa", "pfoa", "ng/mL")], {}, today=TODAY)
    with pytest.raises(pipeline.UndecidedIssues):
        pipeline.apply(analysis, [Mapping("pfoa", "pfoa", "ng/mL")], {"pfoa:negative": "maybe"}, today=TODAY)


def test_above_range_and_not_a_number():
    analysis = run(["pfoa", "bmi"], [["99999", "abc"], ["1", "25"]],
                   [Mapping("pfoa", "pfoa", "ng/mL"), Mapping("bmi", "bmi")])
    assert ("pfoa", "above_range") in analysis.groups and ("bmi", "not_a_number") in analysis.groups


def test_blank_cells_are_missing_not_problems():
    analysis = run(["bmi"], [[""], ["  "], ["22"]], [Mapping("bmi", "bmi")])
    assert not analysis.groups and analysis.columns[0].missing == 2


def test_sex_codes_become_one_code_set():
    out = run(["gender"], [["M"], ["female"], ["1"], ["2"], ["u"]], [Mapping("gender", "sex")], {})
    assert [r[0] for r in out.rows] == ["male", "female", "male", "female", "unknown"]
    assert out.dictionary[-1]["code_set"] == ["male", "female", "unknown"]


def test_unknown_sex_code_is_a_problem():
    analysis = run(["sex"], [["M"], ["x"]], [Mapping("sex", "sex")])
    assert analysis.groups[("sex", "unknown_code")].examples == ["x"]


def test_dates_become_iso_8601_and_the_day_first_assumption_is_reported():
    rows = [["31-01-2024"], ["2024/02/29"], ["05 Mar 1980"], ["03-04-2024"]]
    out = run(["dob"], rows, [Mapping("dob", "birth_date")], {})
    assert [r[0] for r in out.rows] == ["2024-01-31", "2024-02-29", "1980-03-05", "2024-04-03"]
    assert out.report["columns"][0]["dates_read_day_first"] == 1
    assert any("read day first" in a for a in out.report["assumptions"])


def test_bad_and_implausible_dates_are_problems():
    analysis = run(["dob"], [["31-02-2024"], ["1850-01-01"], ["2030-01-01"], ["1990-05-05"]],
                   [Mapping("dob", "birth_date")])
    assert analysis.groups[("dob", "bad_date")].count == 1
    assert analysis.groups[("dob", "date_out_of_range")].count == 2


def test_the_input_is_never_modified():
    header, rows = ["pfoa"], [["-1"], ["2"]]
    before = copy.deepcopy((header, rows))
    run(header, rows, [Mapping("pfoa", "pfoa", "ug/L")], {"pfoa:negative": "drop"})
    assert (header, rows) == before


def test_unmapped_and_identifier_columns_pass_through_unchanged():
    out = run(["Name", "free_text"], [["Ada Lovelace", "hello"]], [Mapping("Name", "person_name")], {})
    assert out.rows == [["Ada Lovelace", "hello"]] and out.header == ["person_name", "free_text"]


def test_mapping_errors():
    with pytest.raises(pipeline.MappingError, match="not in this dataset"):
        pipeline.validate_mappings(["a"], [Mapping("b", "pfoa")], TODAY)
    with pytest.raises(pipeline.MappingError, match="Unknown standard term"):
        pipeline.validate_mappings(["a"], [Mapping("a", "nope")], TODAY)
    with pytest.raises(pipeline.MappingError, match="used once"):
        pipeline.validate_mappings(["a", "b"], [Mapping("a", "pfoa"), Mapping("b", "pfoa")], TODAY)
    with pytest.raises(pipeline.MappingError, match="without an identifier"):
        pipeline.validate_mappings(["a"], [Mapping("a", CUSTOM)], TODAY)
    with pytest.raises(pipeline.MappingError, match="end up with the name"):
        pipeline.validate_mappings(["bmi", "x"], [Mapping("x", "bmi")], TODAY)


def test_a_searched_term_keeps_its_column_name_and_goes_into_the_dictionary():
    m = [Mapping("water", CUSTOM, None, "CHEBI:15377", "water", "ols")]
    out = run(["water"], [["1"]], m, {})
    entry = out.dictionary[-1]
    assert out.header == ["water"] and entry["code"] == "CHEBI:15377" and entry["system"] == "CHEBI"


def test_dictionary_and_report_describe_every_column():
    header, rows = ["PFOA_serum", "conc_unit", "dob", "extra", "txt"], [["1", "ug/L", "01-01-1990", "5", "a"]]
    m = [Mapping("PFOA_serum", "pfoa"), Mapping("conc_unit", "unit_column"), Mapping("dob", "birth_date")]
    out = run(header, rows, m, {})
    by = {d["column"]: d for d in out.dictionary}
    assert list(by) == ["pid", "pfoa", "birth_date", "extra", "txt"]
    assert by["pfoa"]["unit_ucum"] == "ng/mL" and by["pfoa"]["code"].startswith("CHEBI:")
    assert by["pfoa"]["specimen"]["system"] == "UBERON" and by["pfoa"]["role"] == "measurement"
    assert by["birth_date"]["type"] == "date" and by["birth_date"]["code"] is None
    assert by["pid"]["role"] == "identifier" and by["extra"]["type"] == "number" and by["txt"]["type"] == "text"
    assert out.report["rows_in"] == 1 and out.report["rows_out"] == 1
    assert [c["action"] for c in out.report["columns"]] == ["renamed", "removed", "renamed", "kept", "kept"]


def test_text_is_kept_as_written_when_nothing_was_converted_but_a_comma_decimal_is_normalised():
    out = run(["pfoa"], [["1.800"], ["2,5"]], [Mapping("pfoa", "pfoa", "ng/mL")], {})
    assert out.rows == [["1.800"], ["2.5"]]
    rescaled = run(["pfoa"], [["2.415"]], [Mapping("pfoa", "pfoa", "nmol/L")], {})
    assert rescaled.rows[0][0] != "2.415"


def test_the_report_counts_sex_recodes_and_date_reformats():
    out = run(["sex", "dob"], [["male", "1990-01-01"], ["M", "31-01-1990"], ["2", "1990/02/02"]],
              [Mapping("sex", "sex"), Mapping("dob", "birth_date")], {})
    assert out.report["sex_recoded"] == 2 and out.report["dates_reformatted"] == 2
    assert [c["sex_recoded"] for c in out.report["columns"]] == [2, 0]


def test_an_hba1c_column_adds_the_assumption_note():
    out = run(["hba1c"], [["5.5"]], [Mapping("hba1c", "hba1c")], {})
    assert any("HbA1c values are taken to be in %" in a for a in out.report["assumptions"])
    assert not any("HbA1c" in a for a in run(["bmi"], [["22"]], [Mapping("bmi", "bmi")], {}).report["assumptions"])


def test_a_searched_term_is_marked_verified_or_not_in_the_dictionary():
    for verified in (True, False):
        m = [Mapping("water", CUSTOM, None, "CHEBI:15377", "water", "ols" if verified else "user", verified)]
        assert run(["water"], [["1"]], m, {}).dictionary[-1]["verified"] is verified


# ---- ambiguity: the order of dates and the meaning of commas are decided per column, never guessed ----------

def amb(header, rows, m):
    return pipeline.analyse(header, rows, m, TODAY)


def test_slash_dates_with_a_day_above_12_are_read_day_first_and_the_report_says_how():
    rows = [["13/04/2021"], ["03/04/2021"]]
    out = run(["dob"], rows, [Mapping("dob", "birth_date")], {})
    assert [r[0] for r in out.rows] == ["2021-04-13", "2021-04-03"]
    col = out.report["columns"][0]
    assert col["date_order"] == {"order": "dmy", "how": "inferred"}
    assert any("day first" in a and "inferred" in a for a in out.report["assumptions"])


def test_slash_dates_with_a_second_part_above_12_are_read_month_first():
    out = run(["dob"], [["04/13/2021"], ["03/04/2021"]], [Mapping("dob", "birth_date")], {})
    assert [r[0] for r in out.rows] == ["2021-04-13", "2021-03-04"]
    assert out.report["columns"][0]["date_order"] == {"order": "mdy", "how": "inferred"}


@pytest.mark.parametrize("rows", [[["03/04/2021"], ["05/06/2021"]], [["13/04/2021"], ["04/13/2021"], ["03/04/2021"]]])
def test_dates_that_cannot_be_ordered_are_an_issue_and_nothing_is_guessed(rows):
    m = [Mapping("dob", "birth_date")]
    analysis = amb(["dob"], rows, m)
    g = analysis.groups[("dob", "ambiguous_date")]
    assert g.key == "dob:ambiguous_date" and g.count >= 2
    with pytest.raises(pipeline.UndecidedIssues):
        pipeline.apply(analysis, m, {}, today=TODAY)
    with pytest.raises(pipeline.UndecidedIssues):                  # "keep" is not an answer to this question
        pipeline.apply(analysis, m, {"dob:ambiguous_date": "keep"}, today=TODAY)


def test_the_user_chooses_day_first_month_first_or_missing_for_dates():
    rows = [["03/04/2021"], ["05/06/2021"], ["2021-07-08"]]
    m = [Mapping("dob", "birth_date")]
    day = run(["dob"], rows, m, {"dob:ambiguous_date": "day_first"})
    assert [r[0] for r in day.rows] == ["2021-04-03", "2021-06-05", "2021-07-08"]
    assert day.report["columns"][0]["date_order"] == {"order": "dmy", "how": "chosen"}
    assert day.report["issues"] == [{"column": "dob", "kind": "ambiguous_date", "count": 2, "action": "day_first"}]
    month = run(["dob"], rows, m, {"dob:ambiguous_date": "month_first"})
    assert [r[0] for r in month.rows] == ["2021-03-04", "2021-05-06", "2021-07-08"]
    gone = run(["dob"], rows, m, {"dob:ambiguous_date": "missing"})
    assert [r[0] for r in gone.rows] == [None, None, "2021-07-08"] and gone.report["values_set_missing"] == 2


def test_a_choice_can_reveal_further_problems_that_need_their_own_decision():
    rows = [["13/04/2021"], ["04/13/2021"], ["03/04/2021"]]        # conflicting evidence
    m = [Mapping("dob", "birth_date")]
    analysis = amb(["dob"], rows, m)
    with pytest.raises(pipeline.UndecidedIssues) as err:
        pipeline.apply(analysis, m, {"dob:ambiguous_date": "day_first"}, today=TODAY)
    assert [g.key for g in err.value.groups] == ["dob:bad_date"]
    out = pipeline.apply(analysis, m, {"dob:ambiguous_date": "day_first", "dob:bad_date": "drop"}, today=TODAY)
    assert [r[0] for r in out.rows] == ["2021-04-13", "2021-04-03"]
    assert [g.key for g in pipeline.page_groups(analysis, {"dob:ambiguous_date": "day_first"})] == \
        ["dob:ambiguous_date", "dob:bad_date"]


def test_a_decimal_comma_is_inferred_from_the_other_values_of_the_column():
    out = run(["s"], [["2,5"], ["1,234"], ["3"]], [Mapping("s", "infant_shannon_12m")], {})
    assert out.report["columns"][0]["number_style"] == {"style": "decimal", "how": "inferred"}
    assert [r[0] for r in out.rows] == ["2.5", "1.234", "3"]


def test_thousands_commas_are_inferred_too():
    out = run(["x"], [["1,234,567"], ["2,500"]], [Mapping("x", "infant_shannon_12m")], {"x:above_range": "keep"})
    assert out.rows[0][0] == "1.23457e+06" and out.report["columns"][0]["number_style"]["style"] == "thousands"


def test_a_column_of_only_three_digit_commas_is_ambiguous_until_the_user_decides():
    m = [Mapping("bmi", "bmi")]
    analysis = amb(["bmi"], [["1,234"], ["25"], ["2,500"]], m)
    assert analysis.groups[("bmi", "ambiguous_number")].count == 2
    with pytest.raises(pipeline.UndecidedIssues):
        pipeline.apply(analysis, m, {}, today=TODAY)
    dec = run(["bmi"], [["1,234"], ["25"], ["2,500"]], m, {"bmi:ambiguous_number": "decimal",
                                                           "bmi:below_range": "keep"})
    assert [r[0] for r in dec.rows] == ["1.234", "25", "2.5"] and dec.report["columns"][0]["number_style"]["how"] == "chosen"
    thou = run(["bmi"], [["1,234"], ["25"], ["2,500"]], m, {"bmi:ambiguous_number": "thousands",
                                                            "bmi:above_range": "keep"})
    assert thou.rows[0][0] == "1234"
    gone = run(["bmi"], [["1,234"], ["25"], ["2,500"]], m, {"bmi:ambiguous_number": "missing"})
    assert [r[0] for r in gone.rows] == [None, "25", None] and gone.report["values_set_missing"] == 2


def test_an_underscore_is_not_a_number():
    analysis = amb(["bmi"], [["1_000"], ["22"]], [Mapping("bmi", "bmi")])
    assert analysis.groups[("bmi", "not_a_number")].examples == ["1_000"]


def test_blank_cells_are_null_in_the_copy_and_dropped_rows_are_not_counted_as_set_missing():
    m = [Mapping("pfoa", "pfoa", "ng/mL")]
    out = run(["pfoa", "note"], [["1", ""], ["-1", "x"], ["-2", "  "]], m, {"pfoa:negative": "drop"})
    assert out.rows == [["1", None]]
    both = run(["pfoa", "pfos"], [["-1", "-2"], ["3", "4"]], [Mapping("pfoa", "pfoa", "ng/mL"),
                                                               Mapping("pfos", "pfos", "ng/mL")],
               {"pfoa:negative": "missing", "pfos:negative": "drop"})
    assert both.report["values_set_missing"] == 0 and both.rows == [["3", "4"]]


def test_sex_codes_add_the_iso_5218_assumption():
    out = run(["sex"], [["1"], ["2"]], [Mapping("sex", "sex")], {})
    assert any("ISO 5218" in a for a in out.report["assumptions"])
    assert not any("ISO 5218" in a for a in run(["bmi"], [["22"]], [Mapping("bmi", "bmi")], {}).report["assumptions"])


def test_an_unmapped_column_with_leading_zeros_or_identifier_values_is_text():
    out = run(["code", "postal", "count"], [["007", "1234 AB", "5"], ["012", "5678 CD", "6"]], [], {})
    by = {d["column"]: d for d in out.dictionary}
    assert by["code"]["type"] == "text" and by["postal"]["type"] == "text" and by["count"]["type"] == "number"
    flagged = run(["mother_name", "age_x"], [["1", "2"]], [], {})
    assert {d["column"]: d["type"] for d in flagged.dictionary}["mother_name"] == "text"
