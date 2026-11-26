"""The vendored reference files and the builder that writes them (no network: the downloads are replaced)."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

from src.fair import sources
from src.fair.wanted import DATACITE_NEEDED, FAIR_IDS, JSONLD_USED, LICENCES

BUILDER = Path(__file__).resolve().parents[2] / "src" / "fair" / "tools" / "build_sources.py"


def load_builder():
    spec = importlib.util.spec_from_file_location("fair_build_sources", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_fifteen_sub_principles_are_there_in_order_with_their_texts():
    texts = sources.principle_texts()
    assert tuple(texts) == FAIR_IDS and len(texts) == 15
    assert all(len(t) > 20 for t in texts.values())
    assert "persistent identifier" in texts["F1"] and "usage license" in texts["R1.1"]


def test_every_licence_has_an_spdx_identifier_a_name_and_an_spdx_page():
    found = sources.licences()
    assert tuple(l.id for l in found) == LICENCES
    for l in found:
        assert re.fullmatch(r"[A-Za-z0-9.+-]+", l.id) and l.name and l.url == f"https://spdx.org/licenses/{l.id}.html"
    assert sources.licence("CC-BY-4.0") is not None and sources.licence("MIT-ish") is None


def test_the_datacite_file_has_the_mandatory_set_the_namespace_and_a_version():
    assert set(sources.datacite_values("mandatory")) == {"identifier", "creators", "titles", "publisher",
                                                         "publicationYear", "resourceType"}
    assert sources.datacite_values("namespace") == ("http://datacite.org/schema/kernel-4",)
    assert float(sources.datacite_values("version")[0]) >= 4.7
    for kind, value in DATACITE_NEEDED:
        assert (kind, value) in set(sources.datacite_rows()), (kind, value)


def test_every_schemaorg_property_the_code_writes_was_verified_against_the_vocabulary():
    pairs = sources.schemaorg_pairs()
    for type_name, props in JSONLD_USED.items():
        for prop in props:
            assert (type_name, prop) in pairs


def test_the_data_files_name_their_source_and_the_date():
    for name in ("licences.tsv", "fair_principles.tsv", "datacite.tsv", "schemaorg.tsv"):
        head = (sources.DATA_DIR / name).read_text(encoding="utf-8").splitlines()[:3]
        assert any(l.startswith("# Source: https://") and "fetched 20" in l for l in head), name


def test_a_missing_file_says_which_command_to_run(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "DATA_DIR", tmp_path)
    with pytest.raises(sources.SourceError, match="build_sources"):
        sources._rows("licences.tsv", 3)


# ---- the builder: it stops and writes nothing -------------------------------------------------------------

def test_an_unreachable_source_stops_the_builder_and_nothing_is_written(monkeypatch, tmp_path):
    b = load_builder()
    monkeypatch.setattr(b, "DATA", tmp_path)

    def down(url):
        raise b.SourceError(f"cannot read {url}")
    monkeypatch.setattr(b, "fetch", down)
    with pytest.raises(SystemExit):
        b.main()
    assert list(tmp_path.iterdir()) == []


def test_fetch_refuses_an_oversized_answer_and_reports_failures_plainly(monkeypatch):
    b = load_builder()

    class Big:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n): return b"x" * n
    monkeypatch.setattr(b.urllib.request, "urlopen", lambda req, timeout: Big())
    with pytest.raises(SystemExit, match="larger than"):
        b.fetch("https://example.org/x")

    def boom(req, timeout):
        raise OSError("down")
    monkeypatch.setattr(b.urllib.request, "urlopen", boom)
    with pytest.raises(SystemExit, match="cannot read"):
        b.fetch("https://example.org/x")


def test_a_licence_that_spdx_no_longer_lists_stops_the_builder(monkeypatch):
    b = load_builder()
    doc = {"licenseListVersion": "9.9", "releaseDate": "2030-01-01", "licenses": [
        {"licenseId": i, "name": i, "reference": f"https://spdx.org/licenses/{i}.html"} for i in LICENCES[1:]]}
    monkeypatch.setattr(b, "fetch", lambda url: json.dumps(doc).encode())
    with pytest.raises(SystemExit, match="no current licence"):
        b.spdx()
    doc["licenses"].insert(0, {"licenseId": LICENCES[0], "name": "x", "reference": "https://x", "isDeprecatedLicenseId": True})
    with pytest.raises(SystemExit, match="no current licence"):
        b.spdx()


def principle_xml(ids, licence=True):
    ps = "".join(f"<p>{i}. text of {i}</p>" for i in ids)
    lic = '<ali:license_ref xmlns:ali="x">https://creativecommons.org/licenses/by/4.0/</ali:license_ref>' if licence else ""
    return (f"<article>{lic}<boxed-text><caption><title>The FAIR Guiding Principles</title></caption>{ps}"
            "</boxed-text></article>").encode()


def test_the_principles_need_all_fifteen_and_the_licence_statement(monkeypatch):
    b = load_builder()
    monkeypatch.setattr(b, "fetch", lambda url: principle_xml(FAIR_IDS))
    name, header, rows = b.principles()
    assert [r[0] for r in rows] == list(FAIR_IDS) and rows[0][1] == "text of F1"
    monkeypatch.setattr(b, "fetch", lambda url: principle_xml(FAIR_IDS[:-1]))
    with pytest.raises(SystemExit, match="15 sub-principles"):
        b.principles()
    monkeypatch.setattr(b, "fetch", lambda url: principle_xml(FAIR_IDS, licence=False))
    with pytest.raises(SystemExit, match="CC BY 4.0"):
        b.principles()
    monkeypatch.setattr(b, "fetch", lambda url: b"<not xml")
    with pytest.raises(SystemExit, match="not XML"):
        b.principles()


def test_a_schemaorg_property_that_the_type_does_not_allow_stops_the_builder(monkeypatch):
    b = load_builder()
    graph = [{"@id": "schema:Thing", "@type": "rdfs:Class"},
             {"@id": "schema:Dataset", "@type": "rdfs:Class", "rdfs:subClassOf": {"@id": "schema:Thing"}},
             {"@id": "schema:name", "@type": "rdf:Property", "schema:domainIncludes": {"@id": "schema:Thing"}},
             {"@id": "schema:Person", "@type": "rdfs:Class", "rdfs:subClassOf": {"@id": "schema:Thing"}},
             {"@id": "schema:Organization", "@type": "rdfs:Class"}, {"@id": "schema:PropertyValue", "@type": "rdfs:Class"}]
    monkeypatch.setattr(b, "fetch", lambda url: json.dumps({"@graph": graph}).encode())
    with pytest.raises(SystemExit, match="is not a property of"):
        b.schemaorg()
    monkeypatch.setattr(b, "fetch", lambda url: b"[1, 2")
    with pytest.raises(SystemExit, match="unexpected shape"):
        b.schemaorg()


def test_the_download_timeout_defaults_to_30_and_can_be_set_by_option_or_environment(monkeypatch):
    b = load_builder()
    assert b.timeout_from([], {}) == 30
    assert b.timeout_from(["--timeout", "120"], {}) == 120
    assert b.timeout_from([], {"FAIR_BUILDER_TIMEOUT": "90"}) == 90
    assert b.timeout_from(["--timeout", "5"], {"FAIR_BUILDER_TIMEOUT": "90"}) == 5
    for bad in (["--timeout", "x"], ["--timeout", "0"], ["--timeout"]):
        with pytest.raises(SystemExit):
            b.timeout_from(bad, {})


THIRD_PARTY = sources.DATA_DIR / "THIRD_PARTY.md"


def test_the_third_party_notice_names_every_source_with_its_licence():
    text = THIRD_PARTY.read_text(encoding="utf-8")
    for needle in ("sdata.2016.18", "Sci Data 3:160018", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/",
                   "Copyright © 2016, Macmillan Publishers Limited", "whitespace normalised",
                   "schema.org", "CC BY-SA 3.0", "https://schema.org/docs/terms.html",
                   "DataCite Metadata Working Group (2026)", "https://doi.org/10.14454/qdd3-ps68", "4.7",
                   "SPDX License List 3.29.0", "SPDX Workgroup", "not yet confirmed", "reformatted extract"):
        assert needle in text, needle


def test_every_data_file_points_at_the_notice_and_the_principles_name_their_licence():
    for name in ("licences.tsv", "fair_principles.tsv", "datacite.tsv", "schemaorg.tsv"):
        head = [l for l in (sources.DATA_DIR / name).read_text(encoding="utf-8").splitlines() if l.startswith("#")]
        assert any("THIRD_PARTY.md" in l for l in head), name
    principles = (sources.DATA_DIR / "fair_principles.tsv").read_text(encoding="utf-8")
    assert "https://creativecommons.org/licenses/by/4.0/" in principles.split("\nF1\t")[0]


def test_the_builder_writes_the_pointer_into_every_header(monkeypatch, tmp_path):
    b = load_builder()
    monkeypatch.setattr(b, "DATA", tmp_path)
    b.write("x.tsv", ["Source: s"], [("a", "b")])
    assert "THIRD_PARTY.md" in (tmp_path / "x.tsv").read_text(encoding="utf-8")


def test_a_boxed_text_without_a_caption_does_not_crash_the_builder(monkeypatch):
    b = load_builder()
    xml = (b"<article><ali:license_ref xmlns:ali=\"x\">https://creativecommons.org/licenses/by/4.0/</ali:license_ref>"
           b"<boxed-text><p>no caption here</p></boxed-text></article>")
    monkeypatch.setattr(b, "fetch", lambda url: xml)
    with pytest.raises(SystemExit, match="was not found"):
        b.principles()
