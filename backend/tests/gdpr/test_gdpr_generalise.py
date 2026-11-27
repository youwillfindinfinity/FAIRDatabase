"""Generalisation ladders, the search, suppression, and what the PFAS data really allows (no database)."""
import pytest

from gdpr_helpers import QI, SITES, columns, standardised
from src.privacy import generalise as g
from src.privacy import risk


# ---- ladders -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind, level, value, expected", [
    ("date", 0, "1984-03-09", "1984-03-09"), ("date", 1, "1984-03-09", "1984-03"), ("date", 2, "1984-03-09", "1984"),
    ("date", 3, "1984-03-09", "1980-1984"), ("date", 4, "1984-03-09", "1980-1989"), ("date", 5, "1984-03-09", ""),
    ("date", 3, "09-03-1984", "1980-1984"), ("date", 2, "09 Mar 1984", "1984"), ("date", 2, "1984/03/09", "1984"),
    ("date", 0, "13-03-1984", "1984-03-13"), ("date", 1, "13-03-1984", "1984-03"),
    ("date", 0, "09-03-1984", ""), ("date", 1, "09-03-1984", ""),          # day or month first: no safe month, the year is safe
    ("date", 2, "not a date", ""), ("date", 2, "", ""), ("date", 2, None, ""), ("date", 3, "31-02-1984", ""),
    ("postcode", 0, "1234 AB", "1234 AB"), ("postcode", 1, "1234 AB", "1234"), ("postcode", 2, "1234 AB", "123"),
    ("postcode", 3, "1234 AB", "12"), ("postcode", 4, "1234 AB", "1"), ("postcode", 5, "1234 AB", ""),
    ("postcode", 1, "SW1A 1AA", "SW1A"), ("postcode", 4, "SW1A 1AA", "S"),
    ("number", 0, "37", "37"), ("number", 1, "37", "35-39"), ("number", 2, "37", "30-39"), ("number", 3, "37", ""),
    ("number", 1, "37,5", "35-39"), ("number", 1, "-3", "-5--1"), ("number", 1, "abc", ""),
    ("number", 0, "nan", ""), ("number", 1, "nan", ""), ("number", 2, "inf", ""), ("number", 1, "-inf", ""),
    ("number", 0, "1e400", ""), ("number", 1, "1e400", ""), ("number", 2, "1,5e400", ""),
    ("category", 0, "M", "M"), ("category", 1, "M", ""),
])
def test_one_value_at_one_level(kind, level, value, expected):
    assert g.transform(kind, level, value) == expected


def test_every_ladder_has_a_text_for_every_level_and_ends_in_removal():
    for kind, n in g.LEVELS_FOR.items():
        assert len(g.LEVEL_TEXT[kind]) == n and g.removed_level(kind) == n - 1 and g.level_text(kind, n - 1) == "column removed"
        assert g.level_loss(kind, 0) == 0 and g.level_loss(kind, n - 1) == 1


def test_a_column_is_guessed_from_its_values_and_its_name():
    assert g.guess_kind("birth_date", ["1984-03-09", "1990-01-01", "09-03-1984"]) == "date"
    assert g.guess_kind("postcode", ["1234 AB", "5678 CD"]) == "postcode"
    assert g.guess_kind("zip_code", ["12345"]) == "postcode"
    assert g.guess_kind("age", ["37", "41", "29,5"]) == "number"
    assert g.guess_kind("sex", ["male", "female"]) == "category"
    assert g.guess_kind("anything", ["", None]) == "category"


# ---- the search --------------------------------------------------------------------------------------------

def test_a_table_that_is_already_k_anonymous_needs_no_generalisation():
    cols = {"q": ["a"] * 6 + ["b"] * 5}
    s = g.suggest(cols, {"q": "category"}, 5)
    assert s.levels == {"q": 0} and (s.evaluation.suppressed, s.evaluation.k, s.evaluation.kept) == (0, 5, 11)


def test_the_search_generalises_before_it_removes_a_column_and_before_it_suppresses():
    ages = [str(30 + i % 20) for i in range(80)]
    cols = {"age": ages, "sex": ["mf"[i % 2] for i in range(80)]}          # each exact (age, sex) has 4 rows: below k = 5
    s = g.suggest(cols, {"age": "number", "sex": "category"}, 5, 0.0)
    assert s.levels["sex"] == 0 and s.levels["age"] in (1, 2) and s.evaluation.suppressed == 0 and s.evaluation.k >= 5


def test_suppression_removes_whole_small_classes_and_nothing_else():
    cols = {"q": ["a"] * 7 + ["b"] * 2 + ["c"]}
    ev, keep = g.evaluate(cols, {"q": "category"}, {"q": 0}, 5)
    assert (ev.kept, ev.suppressed, ev.k) == (7, 3, 7) and keep.tolist() == [True] * 7 + [False] * 3
    out, keep, ev, normal = g.apply_levels(cols, {"q": "category"}, {"q": 0}, 5)
    assert out == {"q": ["a"] * 7 + ["b"] * 2 + ["c"]} and normal == {"q": 0}     # every row is returned; keep says which stay
    assert risk.assess([[v] for v, kp in zip(out["q"], keep) if kp], [0]).k == 7


def test_the_suppression_cap_decides_between_removing_rows_and_removing_the_column_and_none_means_none():
    cols, kinds = {"q": ["a"] * 8 + ["b"] * 2}, {"q": "category"}
    # exact values would suppress the two "b" rows (20 percent): allowed only when the cap is at least 20 percent
    allowed = g.suggest(cols, kinds, 5, 0.2)
    assert allowed.levels == {"q": 0} and allowed.evaluation.suppressed == 2 and allowed.evaluation.removed_columns == 0
    over = g.suggest(cols, kinds, 5, 0.19)
    assert over.levels == {"q": 1} and over.evaluation.suppressed == 0 and over.evaluation.removed_columns == 1
    none = g.suggest(cols, kinds, 5, 0.0)
    assert none.levels == {"q": 1} and none.evaluation.suppressed == 0           # none means none: the column goes instead


def test_a_column_that_becomes_constant_counts_as_removed_and_is_dropped_from_the_output():
    cols = {"d": ["2024-05-01", "2024-06-01"] * 6, "q": ["a"] * 6 + ["b"] * 6}
    kinds = {"d": "date", "q": "category"}
    out, keep, ev, normal = g.apply_levels(cols, kinds, {"d": 4, "q": 0}, 5)     # 10-year band: one value for everyone
    assert normal["d"] == g.removed_level("date") and "d" not in out and ev.removed_columns == 1 and ev.k == 6
    s = g.suggest(cols, kinds, 5)
    assert s.evaluation.k >= 5 and s.evaluation.removed_columns == 1 and s.evaluation.suppressed == 0


def test_missing_values_make_a_class_of_their_own_which_is_then_suppressed():
    cols = {"q": ["a"] * 6 + ["", None, "b"]}
    ev, keep = g.evaluate(cols, {"q": "category"}, {"q": 0}, 5)
    assert ev.kept == 6 and ev.suppressed == 3


def test_limits_and_bad_input_are_refused():
    with pytest.raises(ValueError):
        g.suggest({}, {}, 5)
    with pytest.raises(ValueError):
        g.suggest({f"c{i}": ["a"] for i in range(5)}, {f"c{i}": "category" for i in range(5)}, 5)
    with pytest.raises(ValueError):
        g.suggest({"q": ["a"] * (g.MAX_ROWS + 1)}, {"q": "category"}, 5)
    assert g.suggest({"q": ["a", "b", "c"]}, {"q": "category"}, 5, 0.0) is None          # fewer rows than k: no plan


def test_a_table_with_fewer_rows_than_k_has_no_plan_because_even_one_class_of_everybody_is_too_small():
    assert g.suggest({"q": ["a", "b"]}, {"q": "category"}, 5, 1.0) is None            # 2 rows, k = 5: nothing reaches k
    ev, keep = g.evaluate({"q": ["a", "b"]}, {"q": "category"}, {"q": 1}, 5)         # the column removed: one class of 2
    assert (ev.kept, ev.suppressed, ev.k) == (0, 2, 0) and not keep.any()
    just = g.suggest({"q": [str(i) for i in range(5)]}, {"q": "category"}, 5, 0.0)    # 5 rows: one class of 5 reaches k = 5
    assert just.levels == {"q": 1} and just.evaluation.kept == 5 and just.evaluation.k == 5


# ---- the PFAS data: can the story's quasi-identifiers really reach k >= 5? -------------------------------------

@pytest.fixture(scope="module")
def sites():
    return {name: standardised(name) for name in SITES}


def prepared(sites, name):
    _, header, _, rows = sites[name]
    cols = columns(header, rows)
    return cols, {c: g.guess_kind(c, v) for c, v in cols.items()}


def test_before_protection_nearly_everyone_is_unique_on_birth_date_postcode_and_delivery_date(sites):
    for name in SITES:
        _, header, _, rows = sites[name]
        pos = {c: i for i, c in enumerate(header)}
        r = risk.assess(rows, [pos[c] for c in QI])
        assert r.k == 1 and r.unique >= 0.95 * len(rows)


# Measured on the generated data (fixed seed). With the default cap of 10% suppression one column goes or is generalised
# hard; keeping all three columns costs 17 to 19% of the rows (the "keep every column" alternative).
EXPECTED = {
    "St. Elara Hospital": dict(removed=["postcode"], suppressed=0, kept=400, keep_all_suppressed=74),
    "Ridgeway Medical Centre": dict(removed=["postcode"], suppressed=35, kept=365, keep_all_suppressed=68),
    "Harbourview Clinic": dict(removed=["birth_date"], suppressed=36, kept=364, keep_all_suppressed=67),
    "Northgate Hospital": dict(removed=["postcode"], suppressed=4, kept=146, keep_all_suppressed=None),
}


@pytest.mark.parametrize("name", SITES)
def test_every_pfas_site_reaches_k_5_with_the_suggested_generalisations_and_little_suppression(sites, name):
    cols, kinds = prepared(sites, name)
    s = g.suggest(cols, kinds, 5, 0.10)
    want = EXPECTED[name]
    assert s is not None and s.evaluation.k >= 5
    assert [c for c, lv in s.levels.items() if lv == g.removed_level(kinds[c])] == want["removed"]
    assert (s.evaluation.suppressed, s.evaluation.kept) == (want["suppressed"], want["kept"])
    assert s.evaluation.suppressed <= 0.10 * len(cols["postcode"])
    out, keep, ev, normal = g.apply_levels(cols, kinds, s.levels, 5)
    kept_rows = [list(t) for t, kp in zip(zip(*out.values()), keep) if kp]
    assert risk.assess(kept_rows, list(range(len(out)))).k >= 5          # re-scored on the table that is actually produced
    if want["keep_all_suppressed"] is not None:
        assert s.keep_all_evaluation.suppressed == want["keep_all_suppressed"] and s.keep_all_evaluation.removed_columns == 0


def test_keeping_all_three_columns_costs_far_more_rows_than_the_default_cap_allows(sites):
    for name in SITES[:3]:
        cols, kinds = prepared(sites, name)
        assert g.suggest(cols, kinds, 5, 0.10).evaluation.removed_columns >= 1
        s = g.suggest(cols, kinds, 5, 0.20)
        assert s.evaluation.removed_columns == 0 and 0.15 < s.evaluation.suppressed / 400 < 0.20


def test_the_search_is_fast_enough_for_a_page_request(sites):
    import time
    cols, kinds = prepared(sites, "Harbourview Clinic")
    t = time.time()
    g.suggest(cols, kinds, 5, 0.10)
    assert time.time() - t < 3


def test_a_number_beyond_a_quadrillion_has_no_band_but_is_kept_exactly_at_level_zero():
    from src.privacy import generalise as gen
    assert gen.transform("number", 1, "1e16") == "" and gen.transform("number", 2, "-2e15") == "" and gen.transform("number", 1, "999999999999999") != ""
    assert gen.transform("number", 0, "1e16") == "1e16"
