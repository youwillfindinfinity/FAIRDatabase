"""Risk of a table: classes, k, who stands out (no database)."""
import pytest

from src.privacy import risk

ROWS = [["a", "1", "x"]] * 5 + [["b", "1", "y"]] * 3 + [["c", "2", "z"]]


def test_k_is_the_size_of_the_smallest_class_and_the_counts_add_up():
    r = risk.assess(ROWS, [0, 1])
    assert (r.rows, r.classes, r.k, r.unique, r.at_risk, r.k_target) == (9, 3, 1, 1, 4, 5)
    assert r.histogram == ((1, 1), (3, 3), (5, 5)) and sum(p for _, p in r.histogram) == r.rows
    assert not r.reached and r.at_risk_share == pytest.approx(4 / 9)


def test_only_the_chosen_columns_make_the_classes():
    assert risk.assess(ROWS, [0]).classes == 3 and risk.assess(ROWS, [1]).classes == 2 and risk.assess(ROWS, [1]).k == 1
    assert risk.assess(ROWS, [0, 1]).classes == 3 and risk.assess(ROWS[:8], [1]).k == 8


def test_the_target_decides_who_is_at_risk_not_k():
    assert risk.assess(ROWS, [0], k_target=3).at_risk == 1
    assert risk.assess(ROWS, [0], k_target=6).at_risk == 9
    assert risk.assess(ROWS[:5], [0], k_target=5).reached and not risk.assess(ROWS[:4], [0], k_target=5).reached


def test_a_missing_value_is_a_value_of_its_own_and_the_row_still_counts():
    rows = [["a"]] * 5 + [[None], [""], ["b"]]
    r = risk.assess(rows, [0])
    assert r.rows == 8 and r.classes == 3 and r.unique == 1 and r.k == 1
    assert dict(r.histogram) == {1: 1, 2: 2, 5: 5}                      # None and "" are the same missing value


def test_numbers_and_text_in_the_same_cell_compare_as_text():
    assert risk.assess([[1], ["1"], [1.0]], [0]).classes == 2             # "1" twice, "1.0" once: text is compared, as stored


def test_an_empty_table_has_k_zero_and_nobody_at_risk_and_no_columns_is_refused():
    r = risk.assess([], [0])
    assert (r.rows, r.k, r.at_risk, r.reached) == (0, 0, 0, False)
    with pytest.raises(ValueError):
        risk.assess(ROWS, [])


def test_the_dots_cover_every_person_and_never_exceed_the_limit():
    v = risk.people_view(risk.assess(ROWS, [0, 1]))
    assert (v["per"], v["red"], v["blue"], v["gone"]) == (1, 4, 5, 0) and v["rows"] == v["total"] == 9 and v["at_risk"] == 4
    big = risk.assess([[str(i)] for i in range(5000)], [0])
    d = risk.people_view(big, limit=400)
    assert d["per"] == 13 and d["red"] + d["blue"] <= 400 and d["red"] * d["per"] >= big.at_risk
    assert d["red"] + d["blue"] >= 5000 // d["per"]
    assert risk.dots(0, 0) == {"per": 1, "red": 0, "blue": 0, "gone": 0}


def test_removed_rows_get_dots_of_their_own_and_every_row_is_counted_once():
    kept = risk.assess([["a"]] * 6, [0])                    # 6 rows kept, nobody below k = 5; 4 more were removed
    v = risk.people_view(kept, suppressed=4)
    assert (v["red"], v["blue"], v["gone"], v["total"]) == (0, 6, 4, 10) and v["suppressed"] == 4
    assert sum((v["red"], v["blue"], v["gone"])) * v["per"] >= v["total"]
    many = risk.people_view(kept, suppressed=2000)           # 2006 rows: one dot stands for 6 of them
    assert many["per"] == 6 and many["gone"] == 334 and many["blue"] == 1 and many["red"] == 0


# ---- P(29) --------------------------------------------------------------------------------------------------

HEADER = ["q", "s", "n"]


def test_p29_is_zero_when_someone_is_alone_in_their_class_and_positive_otherwise():
    alone = [["a", "x", 1], ["a", "y", 2], ["b", "x", 3]]
    assert risk.p29(HEADER, alone, ["q"], ["s"]) == 0.0
    ok = [["a", "x", 1], ["a", "y", 2], ["b", "x", 3], ["b", "y", 4]]
    assert 0.0 < risk.p29(HEADER, ok, ["q"], ["s"]) < 1.0


def test_p29_is_not_computed_without_a_sensitive_attribute_with_two_values_or_with_nothing_to_score():
    rows = [["a", "x", 1], ["a", "x", 2]]
    assert risk.p29(HEADER, rows, ["q"], []) is None
    assert risk.p29(HEADER, rows, ["q"], ["s"]) is None             # one value only
    assert risk.p29(HEADER, [], ["q"], ["s"]) is None
    assert risk.p29(HEADER, rows, ["q"], ["q"]) is None             # the only "sensitive" column is a quasi-identifier


def test_p29_counts_a_row_with_a_missing_quasi_identifier(monkeypatch):
    rows = [["a", "x", 1], ["a", "y", 2], ["b", "x", 3], ["b", "y", 4], [None, "x", 5]]
    assert risk.p29(HEADER, rows, ["q"], ["s"]) == 0.0              # the lone row with a missing value is a class of one


def test_p29_gives_up_above_about_1500_classes_and_the_limit_counts_classes_not_rows():
    assert risk.MAX_P29_CLASSES == 1500
    few = [[f"q{i % 3}", "x" if i % 2 else "y", i] for i in range(6000)]                    # 3 classes, 6000 rows
    assert risk.p29(HEADER, few, ["q"], ["s"]) is not None
    many = [[f"q{i}", "x" if i % 2 else "y", i] for i in range(1501)]                       # 1501 classes
    assert risk.p29(HEADER, many, ["q"], ["s"]) is None
    edge = [[f"q{i // 2}", "x" if i % 2 else "y", i] for i in range(3000)]                  # exactly 1500 classes of 2
    assert risk.p29(HEADER, edge, ["q"], ["s"]) is not None


def test_p29_numeric_sensitive_columns_are_read_as_numbers_and_text_ones_as_text():
    rows = [["a", "x", "1"], ["a", "y", "2"], ["b", "x", "3"], ["b", "y", "4"]]
    assert risk.p29(HEADER, rows, ["q"], ["n"]) is not None and risk.p29(HEADER, rows, ["q"], ["s"]) is not None


def test_a_whitespace_only_cell_is_the_missing_class_and_surrounding_spaces_do_not_split_a_class():
    r = risk.assess([["a"]] * 3 + [[" a "], [None], [""], ["  "], ["\t"]], [0])
    assert r.classes == 2 and r.histogram == ((4, 8),)
    assert r.k == 4 and r.rows == 8
