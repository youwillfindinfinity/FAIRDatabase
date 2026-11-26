"""DataCite Metadata Schema XML export of a dataset (kernel-4 namespace; schema version in ``datacite.tsv``).

The output is re-parsed before it is returned, but it is **not validated against the XSD** (no XML-schema library is
installed and none is added); the test checks every element and attribute against the vendored XSD names instead.

``NEEDED`` lists what this module relies on in the schema; ``tools/build_sources.py`` verifies it. The export is
refused (``ExportError``) until every mandatory property is there. A local identifier is not a DOI: it is written
with ``identifierType="local"`` (the schema leaves that attribute free) and nothing pretends otherwise.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

from . import sources, wanted
from .metadata import missing_mandatory
from .view import View

__all__ = ["NEEDED", "ExportError", "build_xml", "problems"]

NEEDED = wanted.DATACITE_NEEDED
SPDX_SCHEME = "https://spdx.org/licenses/"
ORCID_SCHEME = "https://orcid.org"


class ExportError(ValueError):
    """The export cannot be built yet; the message lists the missing properties."""


def problems(view: View) -> list:
    """What still stands between this dataset and a complete DataCite record (names of properties)."""
    out = ["title", "creators", "publisher", "publication_year"] if view.metadata is None \
        else missing_mandatory(view.metadata)
    if not view.identifier:
        out.append("identifier")
    return out


def _namespace() -> str:
    return sources.datacite_values("namespace")[0]


def build_xml(view: View) -> bytes:
    missing = problems(view)
    if missing:
        raise ExportError("Missing: " + ", ".join(missing))
    md = view.metadata
    ns = _namespace()

    def tag(name):                                   # plain names: the default namespace is declared on the root only
        return name

    # No global namespace registration (that would change how every other ElementTree user writes XML here).
    root = ET.Element(tag("resource"), {
        "xmlns": ns, "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
        "xsi:schemaLocation": f"{ns} https://schema.datacite.org/meta/kernel-4/metadata.xsd"})
    ET.SubElement(root, tag("identifier"), {"identifierType": "local"}).text = view.identifier
    creators = ET.SubElement(root, tag("creators"))
    for c in md.creators:
        el = ET.SubElement(creators, tag("creator"))
        ET.SubElement(el, tag("creatorName")).text = c.name
        if c.orcid:
            ET.SubElement(el, tag("nameIdentifier"), {"nameIdentifierScheme": "ORCID", "schemeURI": ORCID_SCHEME}).text = c.orcid
        if c.affiliation:
            ET.SubElement(el, tag("affiliation")).text = c.affiliation
    ET.SubElement(ET.SubElement(root, tag("titles")), tag("title")).text = md.title
    ET.SubElement(root, tag("publisher")).text = md.publisher
    ET.SubElement(root, tag("publicationYear")).text = str(md.publication_year)
    ET.SubElement(root, tag("resourceType"), {"resourceTypeGeneral": "Dataset"}).text = "Dataset"
    if md.subjects:
        subjects = ET.SubElement(root, tag("subjects"))
        for s in md.subjects:
            ET.SubElement(subjects, tag("subject")).text = s
    if md.language:
        ET.SubElement(root, tag("language")).text = md.language
    descriptions = []
    if md.description:
        descriptions.append(("Abstract", md.description))
    if md.provenance:
        descriptions.append(("Other", "Provenance: " + md.provenance))
    if descriptions:
        parent = ET.SubElement(root, tag("descriptions"))
        for kind, text in descriptions:
            ET.SubElement(parent, tag("description"), {"descriptionType": kind}).text = text
    rights = ET.Element(tag("rightsList"))
    lic = sources.licence(md.licence) if md.access == "open" else None
    if lic:
        ET.SubElement(rights, tag("rights"), {"rightsURI": lic.url, "rightsIdentifier": lic.id,
                                                "rightsIdentifierScheme": "SPDX", "schemeURI": SPDX_SCHEME}).text = lic.name
    elif md.access == "on_request":
        ET.SubElement(rights, tag("rights")).text = ("Access on request, under conditions: " + md.access_conditions
                                                       + " Contact: " + md.access_contact)
    if len(rights):
        root.append(rights)
    if md.related:
        related = ET.SubElement(root, tag("relatedIdentifiers"))
        for r in md.related:
            el = ET.SubElement(related, tag("relatedIdentifier"),
                               {"relatedIdentifierType": r.identifier_type, "relationType": r.relation_type})
            el.text = r.identifier
    if md.funding:
        funding = ET.SubElement(root, tag("fundingReferences"))
        for f in md.funding:
            el = ET.SubElement(funding, tag("fundingReference"))
            ET.SubElement(el, tag("funderName")).text = f.funder
            if f.award:
                ET.SubElement(el, tag("awardNumber")).text = f.award
    try:
        out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        ET.fromstring(out)                          # the record must be well-formed XML, whatever it holds
    except (ET.ParseError, UnicodeError, ValueError):
        raise ExportError("The record contains characters that cannot be written as XML; edit the description.") from None
    return out
