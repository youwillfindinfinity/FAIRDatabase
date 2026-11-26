"""Write the vendored reference files in ``data/``. Run by hand, online, from ``backend``:

    python3 src/fair/tools/build_sources.py

Nothing in them is typed by hand. Every fact is read from its authoritative source and the run stops, writing
nothing, when a source cannot be reached, answers something unexpected, or no longer contains what the code
uses (a licence, a DataCite element, a schema.org property, one of the 15 FAIR sub-principles).

  licences.tsv           SPDX licence list (https://spdx.org/licenses/licenses.json)
  fair_principles.tsv    The FAIR Guiding Principles, Box 2 of Wilkinson et al. 2016, Scientific Data
                         (Europe PMC full text, https://www.ebi.ac.uk/europepmc/webservices/rest/PMC4792175/fullTextXML, CC BY 4.0)
  datacite.tsv           DataCite Metadata Schema 4.x XSD (https://schema.datacite.org/meta/kernel-4.7/)
  schemaorg.tsv          schema.org vocabulary (https://schema.org/version/latest/schemaorg-current-https.jsonld)

Every download has a timeout (default 30 seconds) and a size cap, and is parsed defensively. Europe PMC can be
slow and may need about 120 seconds: pass ``--timeout 120`` or set ``FAIR_BUILDER_TIMEOUT=120``.
"""
import datetime
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent.parent))      # backend/, so that "src" imports

from src.fair.wanted import DATACITE_NEEDED, FAIR_IDS, JSONLD_USED, LICENCES  # noqa: E402

DATA = HERE.parent / "data"
TODAY = datetime.date.today().isoformat()
TIMEOUT = 30
CAP = 10_000_000
UA = "fairdatabase-source-builder"
SPDX_URL = "https://spdx.org/licenses/licenses.json"
ARTICLE_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC4792175/fullTextXML"
DATACITE_BASE = "https://schema.datacite.org/meta/kernel-4.7/"
SCHEMAORG_URL = "https://schema.org/version/latest/schemaorg-current-https.jsonld"
XS = "{http://www.w3.org/2001/XMLSchema}"


class SourceError(SystemExit):
    pass


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(CAP + 1)
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"cannot read {url}: {type(exc).__name__}: stopping, nothing written")
    if len(data) > CAP:
        raise SourceError(f"{url} is larger than {CAP} bytes: stopping, nothing written")
    return data


def write(name, header, rows):
    header = [*header, "Third-party notice, licence and attribution: see THIRD_PARTY.md in this folder."]
    text = "".join(f"# {h}\n" for h in header) + "".join("\t".join(r) + "\n" for r in rows)
    (DATA / name).write_text(text, encoding="utf-8")
    print(f"wrote {DATA / name} ({len(rows)} rows)")


def spdx():
    try:
        doc = json.loads(fetch(SPDX_URL))
        by_id = {l["licenseId"]: l for l in doc["licenses"]}
        version, released = doc["licenseListVersion"], doc["releaseDate"]
    except (ValueError, KeyError, TypeError):
        raise SourceError("the SPDX list has an unexpected shape: nothing written")
    rows = []
    for lid in LICENCES:
        lic = by_id.get(lid)
        if lic is None or lic.get("isDeprecatedLicenseId"):
            raise SourceError(f"SPDX has no current licence {lid!r}: nothing written")
        rows.append((lid, lic["name"], lic["reference"]))
    return ("licences.tsv", [f"Source: {SPDX_URL}, SPDX licence list {version} released {released}, fetched {TODAY}.",
                             "Columns: SPDX licence identifier, name, reference page. A subset of the list. Terms of the list data: see https://spdx.org/licenses/ (not checked by this script).",
                             "Written by src/fair/tools/build_sources.py."], rows)


def principles():
    try:
        root = ET.fromstring(fetch(ARTICLE_URL))
    except ET.ParseError:
        raise SourceError("the Europe PMC answer is not XML: nothing written")
    licence_ok = any("creativecommons.org/licenses/by/4.0" in "".join(el.itertext()) for el in root.iter()
                     if el.tag.endswith("license_ref"))
    if not licence_ok:
        raise SourceError("the article no longer states its CC BY 4.0 licence: nothing written")
    box = next((b for b in root.iter("boxed-text")
                if b.find("caption/title") is not None
                and "".join(b.find("caption/title").itertext()).strip() == "The FAIR Guiding Principles"), None)
    if box is None:
        raise SourceError("the FAIR Guiding Principles box was not found: nothing written")
    found = {}
    for p in box.iter("p"):
        m = re.match(r"^([FAIR]\d(?:\.\d)?)\.?\s+(\S.*)$", " ".join("".join(p.itertext()).split()))
        if m:
            found.setdefault(m.group(1), m.group(2))
    if tuple(sorted(found)) != tuple(sorted(FAIR_IDS)):
        raise SourceError(f"expected the 15 sub-principles {FAIR_IDS}, found {sorted(found)}: nothing written")
    rows = [(fid, found[fid]) for fid in FAIR_IDS]
    return ("fair_principles.tsv", [f"Source: {ARTICLE_URL} (Europe PMC full text of Wilkinson et al. 2016, Scientific Data 3:160018, doi 10.1038/sdata.2016.18, box 'The FAIR Guiding Principles'), fetched {TODAY}.",
                                    "Licence: CC BY 4.0, https://creativecommons.org/licenses/by/4.0/ (stated in the article's licence element); whitespace normalised (adapted).",
                                    "Columns: sub-principle, text exactly as in the box."], rows)


def _xsd(name):
    return ET.fromstring(fetch(DATACITE_BASE + name))


def _enum(root, type_name):
    for st in root.iter(XS + "simpleType"):
        if st.get("name") == type_name:
            return [e.get("value") for e in st.iter(XS + "enumeration")]
    raise SourceError(f"DataCite type {type_name!r} not found: nothing written")


def datacite():
    main_text = fetch(DATACITE_BASE + "metadata.xsd").decode("utf-8")
    versions = re.findall(r"\d{4}-\d{2}-\d{2} v(\d+\.\d+(?:\.\d+)?):", main_text)
    if not versions:
        raise SourceError("no schema version found in the DataCite XSD: nothing written")
    root = ET.fromstring(main_text)
    resource = next((e for e in root.findall(XS + "element") if e.get("name") == "resource"), None)
    if resource is None:
        raise SourceError("DataCite XSD has no 'resource' element: nothing written")
    children = [e for e in resource.find(f".//{XS}all") if e.tag == XS + "element"]
    rows = [("version", versions[-1]), ("namespace", root.get("targetNamespace", ""))]
    rows += [("resource_child", e.get("name")) for e in children]
    rows += [("mandatory", e.get("name")) for e in children if e.get("minOccurs") != "0"]
    rows += [("element", n) for n in sorted({e.get("name") for e in root.iter(XS + "element") if e.get("name")})]
    rows += [("attribute", n) for n in sorted({a.get("name") for a in root.iter(XS + "attribute") if a.get("name")})]
    for file, type_name in (("datacite-relationType-v4.xsd", "relationType"),
                            ("datacite-relatedIdentifierType-v4.xsd", "relatedIdentifierType"),
                            ("datacite-resourceType-v4.xsd", "resourceType"),
                            ("datacite-descriptionType-v4.xsd", "descriptionType")):
        rows += [(f"enum:{type_name}", v) for v in _enum(_xsd("include/" + file), type_name)]
    have = {tuple(r) for r in rows}
    for kind, value in DATACITE_NEEDED:
        if (kind, value) not in have:
            raise SourceError(f"DataCite {versions[-1]} has no {kind} {value!r} that the code uses: nothing written")
    return ("datacite.tsv", [f"Source: {DATACITE_BASE}metadata.xsd and include/*.xsd (DataCite Metadata Schema {versions[-1]}), fetched {TODAY}.",
                             "Columns: kind (version, namespace, resource_child, mandatory, element, attribute, enum:<type>), value.",
                             "Written by src/fair/tools/build_sources.py."], rows)


def schemaorg():
    try:
        graph = json.loads(fetch(SCHEMAORG_URL))["@graph"]
    except (ValueError, KeyError, TypeError):
        raise SourceError("the schema.org file has an unexpected shape: nothing written")
    node = {n.get("@id"): n for n in graph if isinstance(n, dict)}

    def ids(value):
        return [v["@id"] for v in (value if isinstance(value, list) else [value]) if isinstance(v, dict) and "@id" in v]

    def ancestors(cls, seen=None):
        seen = seen if seen is not None else set()
        if cls not in seen:
            seen.add(cls)
            for parent in ids((node.get(cls) or {}).get("rdfs:subClassOf", [])):
                ancestors(parent, seen)
        return seen

    rows = []
    for type_name, props in JSONLD_USED.items():
        if f"schema:{type_name}" not in node:
            raise SourceError(f"schema.org has no type {type_name!r}: nothing written")
        allowed = ancestors(f"schema:{type_name}")
        for prop in props:
            p = node.get(f"schema:{prop}")
            if not p or p.get("@type") != "rdf:Property" or not (set(ids(p.get("schema:domainIncludes", []))) & allowed):
                raise SourceError(f"schema.org: {prop!r} is not a property of {type_name!r}: nothing written")
            rows.append((type_name, prop))
    return ("schemaorg.tsv", [f"Source: {SCHEMAORG_URL}, fetched {TODAY}.",
                             "Columns: schema.org type, property that the type (or an ancestor) allows, as verified by build_sources.py.",
                             "Terms of the vocabulary: see https://schema.org/docs/terms.html (not checked by this script)."], rows)


def timeout_from(argv, environ):
    """The download timeout in seconds: ``--timeout N``, else FAIR_BUILDER_TIMEOUT, else 30."""
    raw = environ.get("FAIR_BUILDER_TIMEOUT")
    if "--timeout" in argv:
        i = argv.index("--timeout")
        raw = argv[i + 1] if i + 1 < len(argv) else ""
    if raw is None:
        return 30
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if not 1 <= value <= 600:
        raise SystemExit("the timeout must be a whole number of seconds from 1 to 600")
    return value


def main():
    global TIMEOUT
    TIMEOUT = timeout_from(sys.argv[1:], __import__("os").environ)
    results = [spdx(), principles(), datacite(), schemaorg()]       # all four succeed or nothing is written
    DATA.mkdir(parents=True, exist_ok=True)
    for name, header, rows in results:
        write(name, header, rows)


if __name__ == "__main__":
    main()
