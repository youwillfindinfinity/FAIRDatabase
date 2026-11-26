"""The DataCite XML export and the schema.org JSON-LD: only vocabulary the sources allow, valid, escaped."""
import json
import xml.etree.ElementTree as ET

import pytest

from fair_helpers import IDENT, WALK, view
from src.fair import datacite, jsonld, sources
from src.fair.metadata import Creator, Funding, Metadata, Related

NS = "{http://datacite.org/schema/kernel-4}"
FULL = Metadata(
    title="T <b>&", publisher="P", publication_year=2025, description="D & <script>x</script>", language="en",
    creators=(Creator("Ada Example", "0000-0002-1825-0097", "A University"),), subjects=("PFAS", "serum"),
    related=(Related("https://example.org/p", "URL", "IsDerivedFrom"),), funding=(Funding("A Funder", "G-1"),),
    provenance="Made here.", access="open", licence="CC-BY-4.0")


def test_the_xml_has_every_mandatory_property_and_only_names_from_the_schema():
    root = ET.fromstring(datacite.build_xml(view(FULL)))
    assert root.tag == NS + "resource"
    children = {c.tag.replace(NS, "") for c in root}
    assert set(sources.datacite_values("mandatory")) <= children
    assert children <= set(sources.datacite_values("resource_child"))
    elements, attributes = set(sources.datacite_values("element")), set(sources.datacite_values("attribute"))
    for el in root.iter():
        assert el.tag.replace(NS, "") in elements | {"resource"}, el.tag
        for attr in el.attrib:
            assert attr.split("}")[-1] in attributes | {"schemaLocation"}, attr


def test_the_identifier_is_marked_local_not_doi_and_the_resource_type_is_dataset():
    root = ET.fromstring(datacite.build_xml(view(FULL)))
    ident = root.find(NS + "identifier")
    assert ident.text == IDENT and ident.get("identifierType") == "local"
    rt = root.find(NS + "resourceType")
    assert rt.get("resourceTypeGeneral") == "Dataset" and "Dataset" in sources.datacite_values("enum:resourceType")


def test_licence_creators_related_and_funding_are_written_with_their_attributes():
    root = ET.fromstring(datacite.build_xml(view(FULL)))
    rights = root.find(f"{NS}rightsList/{NS}rights")
    assert rights.get("rightsIdentifier") == "CC-BY-4.0" and rights.get("rightsIdentifierScheme") == "SPDX"
    assert rights.get("rightsURI") == "https://spdx.org/licenses/CC-BY-4.0.html"
    ni = root.find(f"{NS}creators/{NS}creator/{NS}nameIdentifier")
    assert ni.text == "0000-0002-1825-0097" and ni.get("nameIdentifierScheme") == "ORCID"
    rel = root.find(f"{NS}relatedIdentifiers/{NS}relatedIdentifier")
    assert rel.get("relationType") in sources.datacite_values("enum:relationType")
    assert rel.get("relatedIdentifierType") in sources.datacite_values("enum:relatedIdentifierType")
    assert root.find(f"{NS}fundingReferences/{NS}fundingReference/{NS}awardNumber").text == "G-1"


def test_access_on_request_is_written_as_rights_text_without_a_licence_identifier():
    root = ET.fromstring(datacite.build_xml(view(WALK)))
    rights = root.find(f"{NS}rightsList/{NS}rights")
    assert rights.text.startswith("Access on request, under conditions:") and rights.get("rightsIdentifier") is None


def test_text_is_escaped_so_the_xml_stays_well_formed():
    raw = datacite.build_xml(view(FULL))
    assert b"<script>" not in raw and b"&lt;script&gt;" in raw
    assert ET.fromstring(raw).find(f"{NS}titles/{NS}title").text == "T <b>&"


@pytest.mark.parametrize("md, identifier, missing", [
    (None, IDENT, ["title", "creators", "publisher", "publication_year"]),
    (Metadata(title="T"), IDENT, ["creators", "publisher", "publication_year"]),
    (WALK, "", ["identifier"]),
])
def test_the_export_is_refused_until_every_mandatory_property_is_there(md, identifier, missing):
    v = view(md, identifier=identifier)
    assert datacite.problems(v) == missing
    with pytest.raises(datacite.ExportError, match=missing[0]):
        datacite.build_xml(v)


def test_jsonld_uses_only_vocabulary_the_sources_verified():
    doc = jsonld.build(view(FULL))
    assert doc["@context"] == "https://schema.org" and doc["@type"] == "Dataset"
    assert jsonld.check_vocabulary(doc) == []
    assert set(doc) - {"@context", "@type"} <= set(jsonld.USED["Dataset"])
    assert doc["license"] == "https://spdx.org/licenses/CC-BY-4.0.html" and doc["isAccessibleForFree"] is True
    assert doc["creator"][0]["sameAs"] == "https://orcid.org/0000-0002-1825-0097"
    assert doc["datePublished"] == "2025" and doc["url"].endswith(IDENT)


def test_jsonld_on_request_and_variables_skip_identifier_columns_and_unverified_codes():
    doc = jsonld.build(view(WALK))
    assert doc["isAccessibleForFree"] is False and "license" not in doc and doc["conditionsOfAccess"]
    names = {v["name"] for v in doc["variableMeasured"]}
    assert "PFOA" in names and "PERSON_NAME" not in names and "POSTCODE" not in names
    unverified = ({"column": "w", "concept": "custom", "label": "water", "code": "CHEBI:15377", "unit_ucum": None,
                   "type": "text", "role": "other", "verified": False},)
    out = jsonld.build(view(WALK, dictionary=unverified))["variableMeasured"][0]
    assert "propertyID" not in out


def test_the_property_check_catches_anything_outside_the_verified_list():
    assert jsonld.check_vocabulary({"@type": "Dataset", "name": "x", "madeUpProperty": 1}) == ["Dataset.madeUpProperty"]
    assert jsonld.check_vocabulary({"@type": "Dataset", "creator": [{"@type": "Person", "shoeSize": 1}]}) == ["Person.shoeSize"]


def test_an_empty_view_gives_a_minimal_valid_document():
    assert jsonld.build(view(None, identifier="")) == {"@context": "https://schema.org", "@type": "Dataset"}


def test_the_embedded_json_cannot_close_the_script_tag():
    from flask import Flask, render_template_string
    app = Flask(__name__)
    with app.test_request_context():
        html = render_template_string("<script>{{ d|tojson }}</script>", d=jsonld.build(view(FULL)))
    assert html.count("</script>") == 1 and "\\u003c/script\\u003e" in html
    assert json.loads(html[len("<script>"):-len("</script>")])["description"].startswith("D &")


@pytest.mark.parametrize("bad", ["a\ufffeb", "a\uffffb", "a\ud800b", "a\x0bb"])
def test_a_record_that_cannot_be_written_as_xml_is_refused_not_exported(bad):
    md = Metadata(title=bad, publisher="P", publication_year=2025, creators=(Creator("Ada"),))
    with pytest.raises(datacite.ExportError, match="cannot be written as XML"):
        datacite.build_xml(view(md))
    for field in ("publisher", "description"):
        with pytest.raises(datacite.ExportError):
            datacite.build_xml(view(Metadata(title="T", publisher=bad if field == "publisher" else "P", publication_year=2025,
                                             creators=(Creator("Ada"),), description=bad if field == "description" else "")))


def test_the_output_is_reparsed_before_it_is_returned(monkeypatch):
    seen = []
    real = ET.fromstring
    monkeypatch.setattr(datacite.ET, "fromstring", lambda raw: seen.append(raw) or real(raw))
    out = datacite.build_xml(view(FULL))
    assert seen == [out]


def test_building_the_export_does_not_touch_the_global_namespace_registry():
    before = dict(ET._namespace_map)
    datacite.build_xml(view(FULL))
    assert ET._namespace_map == before


def test_the_default_namespace_is_declared_once_on_the_root_and_no_prefixes_leak():
    raw = datacite.build_xml(view(FULL)).decode("utf-8")
    assert raw.count('xmlns="http://datacite.org/schema/kernel-4"') == 1 and "ns0:" not in raw
    assert ET.fromstring(raw.encode()).get("{http://www.w3.org/2001/XMLSchema-instance}schemaLocation")
