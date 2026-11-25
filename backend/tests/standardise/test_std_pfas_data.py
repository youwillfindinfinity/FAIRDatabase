"""The standardiser against the PFAS data exactly as generated: every messy header, unit, date and negative value
the generator plants is covered, and the three story missions would complete."""
import pytest

from plugins.pipeline_demo.datasets import pfas
from plugins.pipeline_demo.story import load_stories, mission_matches
from src.dashboard.helpers import _clean_identifier
from src.standardise import headers, pipeline
from src.standardise.pipeline import Mapping

SITES = {s.name: s for s in pfas.build().sites}


def prepared(site):
    """Header as the upload stores it, rows without the patient key, and the suggested mappings."""
    header = [_clean_identifier(c) for c in site.columns]
    rows = [list(r[1:]) for r in site.rows]
    suggestions = headers.suggest_columns(header)
    mappings = [Mapping(c, s.concept, s.unit) for c, s in suggestions.items()]
    return header, rows, suggestions, mappings


@pytest.mark.parametrize("name", list(SITES))
def test_every_column_gets_a_suggestion(name):
    header, rows, suggestions, mappings = prepared(SITES[name])
    assert [c for c in header if c not in suggestions] == []


@pytest.mark.parametrize("name, unit_source", [
    ("St. Elara Hospital", "header"), ("Ridgeway Medical Centre", "column"),
    ("Harbourview Clinic", "header"), ("Northgate Hospital", "header"),
])
def test_units_are_found_in_headers_or_in_the_unit_column(name, unit_source):
    header, rows, suggestions, mappings = prepared(SITES[name])
    concentration = [m for m in mappings if m.concept in ("pfoa", "pfos")]
    assert len(concentration) == 2
    if unit_source == "header":
        assert all(m.unit for m in concentration)
    else:
        assert all(m.unit is None for m in concentration)
        assert any(m.concept == "unit_column" for m in mappings)


@pytest.mark.parametrize("name", list(SITES))
def test_negative_concentrations_are_found_for_both_compounds(name):
    header, rows, _, mappings = prepared(SITES[name])
    analysis = pipeline.analyse(header, rows, mappings)
    negatives = {k[0]: g.count for k, g in analysis.groups.items() if k[1] == "negative"}
    assert len(negatives) == 2 and all(n >= 2 for n in negatives.values())
    assert {k[1] for k in analysis.groups} == {"negative"}        # nothing else is wrong in the generated data


@pytest.mark.parametrize("name", list(SITES))
def test_all_four_date_formats_are_read(name):
    header, rows, _, mappings = prepared(SITES[name])
    analysis = pipeline.analyse(header, rows, mappings)
    assert not [k for k in analysis.groups if k[1] in ("bad_date", "date_out_of_range")]
    out = pipeline.apply(analysis, mappings, {g.key: "keep" for g in analysis.groups.values()})
    dates = [d for d in out.dictionary if d["type"] == "date"]
    assert [d["column"] for d in dates] == ["birth_date", "delivery_date"]
    col = {c: i for i, c in enumerate(out.header)}
    for r in out.rows:
        assert r[col["birth_date"]][4] == "-" and len(r[col["birth_date"]]) == 10
        assert r[col["delivery_date"]][:2] == "20"


def test_the_three_main_hospitals_end_up_in_the_same_unit():
    medians = {}
    for name in ("St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic"):
        header, rows, _, mappings = prepared(SITES[name])
        analysis = pipeline.analyse(header, rows, mappings)
        info = next(i for i in analysis.columns if i.concept == "pfoa")
        medians[name] = info.after[1]
    assert max(medians.values()) / min(medians.values()) < 1.25        # one log-normal median, 1.8, in every unit
    for name in ("St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic"):
        assert medians[name] == pytest.approx(1.8, rel=0.2)


def test_the_story_missions_complete_with_the_events_the_pages_emit():
    story = load_stories()["pfas"]
    header, rows, suggestions, mappings = prepared(SITES["Harbourview Clinic"])
    analysis = pipeline.analyse(header, rows, mappings)
    decisions = {g.key: "missing" for g in analysis.groups.values()}
    out = pipeline.apply(analysis, mappings, decisions, patient_column="pat_no")
    events = {
        "standardise.mapping_saved": {"dataset_id": 1, "mapped_columns": len(mappings), "unmapped_columns": 0},
        "standardise.units_harmonised": {"dataset_id": 1, "converted_values": out.converted_values, "concepts": 2},
        "standardise.value_issues_resolved": {"dataset_id": 1, "issues": len(analysis.groups),
                                              "resolved": out.resolved},
    }
    for slug, event in (("map-terms", "standardise.mapping_saved"), ("harmonise-units", "standardise.units_harmonised"),
                        ("impossible-values", "standardise.value_issues_resolved")):
        assert mission_matches(story.mission(slug), event, events[event]), slug
    assert out.converted_values > 0 and out.resolved >= 2


def test_event_payloads_match_the_catalogue():
    from plugins.pipeline_demo.catalogue import check_technical
    assert check_technical("standardise.mapping_saved", {"dataset_id": 1, "mapped_columns": 3, "unmapped_columns": 0}) == []
    assert check_technical("standardise.units_harmonised", {"dataset_id": 1, "converted_values": 4, "concepts": 2}) == []
    assert check_technical("standardise.value_issues_resolved", {"dataset_id": 1, "issues": 2, "resolved": 5}) == []
