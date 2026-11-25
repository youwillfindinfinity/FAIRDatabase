"""The optional ontology search: parsing, validation and the offline fallback (no network)."""
import io
import json
import urllib.error

import pytest

from src.standardise import ols


class Response(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def opener_for(payload):
    seen = {}

    def opener(url, timeout):
        seen["url"], seen["timeout"] = url, timeout
        return Response(json.dumps(payload).encode())

    opener.seen = seen
    return opener


def test_hits_are_parsed_and_cleaned():
    docs = [{"obo_id": "CHEBI:15377", "label": "water", "ontology_name": "chebi"},
            {"obo_id": "CHEBI:15377", "label": "water", "ontology_name": "chebi"},      # duplicate
            {"obo_id": "bad id", "label": "x", "ontology_name": "chebi"},               # invalid code
            {"obo_id": "PATO:0000047", "label": "", "ontology_name": "pato"},           # no label
            {"label": "no code"}]
    opener = opener_for({"response": {"docs": docs}})
    assert ols.search("water", opener=opener) == [{"code": "CHEBI:15377", "label": "water", "ontology": "chebi"}]
    assert "q=water" in opener.seen["url"] and opener.seen["timeout"] == ols.TIMEOUT


def test_only_the_typed_words_are_sent():
    opener = opener_for({"response": {"docs": []}})
    ols.search("blood serum", opener=opener)
    assert opener.seen["url"].startswith(ols.OLS_URL + "?q=blood+serum&")


@pytest.mark.parametrize("failure", [urllib.error.URLError("down"), TimeoutError(), OSError("net")])
def test_a_network_failure_is_offline(failure):
    def opener(url, timeout):
        raise failure
    with pytest.raises(ols.OlsOffline):
        ols.search("water", opener=opener)


def test_an_unusable_answer_is_offline():
    with pytest.raises(ols.OlsOffline):
        ols.search("water", opener=opener_for({"unexpected": 1}))


@pytest.mark.parametrize("term", ["", "a", "x" * 81, None])
def test_bad_terms_are_refused_before_any_request(term):
    def opener(url, timeout):
        raise AssertionError("no request expected")
    with pytest.raises(ValueError):
        ols.search(term, opener=opener)


def test_code_and_label_validators():
    assert ols.valid_code("CHEBI:15377") and ols.valid_code("NCBITaxon:562") and ols.valid_code("LOINC:4548-4")
    assert not ols.valid_code("15377") and not ols.valid_code("a:b c") and not ols.valid_code(None)
    assert ols.valid_label("water") and not ols.valid_label("") and not ols.valid_label("a\nb")
    assert not ols.valid_label("x" * 201)


def test_verify_needs_an_exact_code_and_label_match():
    docs = [{"obo_id": "CHEBI:15377", "label": "Water", "ontology_name": "chebi"}]
    opener = opener_for({"response": {"docs": docs}})
    assert ols.verify("CHEBI:15377", "water", opener=opener) is True
    assert ols.verify("CHEBI:15378", "water", opener=opener) is False
    assert ols.verify("CHEBI:15377", "hydrogen", opener=opener) is False
    assert ols.verify("CHEBI:15377", "a", opener=opener) is False                  # too short to search


def test_verify_is_none_when_offline():
    def opener(url, timeout):
        raise OSError("net")
    assert ols.verify("CHEBI:15377", "water", opener=opener) is None


@pytest.mark.parametrize("docs", [[None, 3, "text", ["x"]], [{"obo_id": 5, "label": ["x"]}], "oops", [{"obo_id": "CHEBI:1", "label": 7}]])
def test_a_malformed_answer_gives_an_empty_result_not_an_error(docs):
    assert ols.search("water", opener=opener_for({"response": {"docs": docs}})) == []
