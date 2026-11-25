"""Write ``data/concepts.tsv``: the external identifier of every concept in ``specs.py`` that has one.

Run by hand, online, from ``backend``:

    python3 src/standardise/tools/build_concepts.py

Every label is looked up by exact match: ChEBI, PATO, UBERON and NCBI Taxonomy in EBI OLS4
(https://www.ebi.ac.uk/ols4/), LOINC in the NLM Clinical Tables LOINC service
(https://clinicaltables.nlm.nih.gov/), which serves the official LOINC table. A label with no
unique exact match is reported and the file is NOT written, so no identifier is ever typed from
memory or left unverified. Same rule as ``plugins/pipeline_demo/datasets/tools/build_vocab.py``.
"""
import datetime
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent.parent))      # backend/, so that "src" imports

from src.standardise.specs import SPECS  # noqa: E402

OUT = HERE.parent / "data" / "concepts.tsv"
OLS = "https://www.ebi.ac.uk/ols4/api/search"
OLS_V2 = "https://www.ebi.ac.uk/ols4/api/v2/ontologies"
NLM = "https://clinicaltables.nlm.nih.gov/api/loinc_items/v3/search"
TODAY = datetime.date.today().isoformat()
HOMEPAGES = {
    "chebi": "https://www.ebi.ac.uk/chebi/", "pato": "https://github.com/pato-ontology/pato/",
    "uberon": "https://uberon.org/", "ncbitaxon": "https://www.ncbi.nlm.nih.gov/taxonomy",
    "loinc": "https://loinc.org/",
}


def _get(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


def lookup_ols(label, ontology):
    query = urllib.parse.urlencode({"q": label, "ontology": ontology, "exact": "true", "type": "class",
                                    "rows": 5, "fieldList": "obo_id,label"})
    docs = [d for d in _get(f"{OLS}?{query}")["response"]["docs"] if d["label"].lower() == label.lower()]
    return (docs[0]["obo_id"], docs[0]["label"]) if len(docs) == 1 else None


def lookup_loinc(long_name):
    query = urllib.parse.urlencode({"terms": long_name, "df": "LOINC_NUM,LONG_COMMON_NAME", "maxList": 20})
    rows = _get(f"{NLM}?{query}")[3] or []
    hits = [r for r in rows if r[1] == long_name]
    return (f"LOINC:{hits[0][0]}", hits[0][1]) if len(hits) == 1 else None


def lookup_licence(ontology):
    """(label, url) of the licence OLS4 states for the ontology; None when it states none."""
    lic = _get(f"{OLS_V2}/{ontology}").get("license") or {}
    return (lic["label"], lic["url"]) if lic.get("label") and lic.get("url") else None


def main():
    found, missing = [], []
    for spec in SPECS:
        if not spec["ontology"]:
            continue
        lookup = lookup_loinc if spec["ontology"] == "loinc" else lambda l: lookup_ols(l, spec["ontology"])
        hit = lookup(spec["lookup"])
        if hit is None:
            missing.append((spec["key"], spec["ontology"], spec["lookup"]))
        else:
            found.append((spec["key"], spec["ontology"], hit[0], hit[1]))
        time.sleep(0.2)
    if missing:
        sys.exit(f"{len(missing)} labels have no unique exact match, nothing written: {missing}")
    licences = {}
    for ontology in sorted({f[1] for f in found} - {"loinc"}):
        hit = lookup_licence(ontology)
        if hit is None:
            sys.exit(f"OLS4 states no licence for {ontology}, nothing written")
        licences[ontology] = hit
    codes = [f[2] for f in found]
    if len(set(codes)) != len(codes):
        sys.exit(f"two concepts resolved to the same identifier, nothing written: {codes}")
    header = [
        f"Identifiers looked up on {TODAY} by src/standardise/tools/build_concepts.py: ChEBI, PATO, UBERON and "
        "NCBI Taxonomy in EBI OLS4 (https://www.ebi.ac.uk/ols4/), LOINC in the NLM Clinical Tables LOINC service "
        "(https://clinicaltables.nlm.nih.gov/).",
        "This file lists identifiers and the labels they matched, nothing else. Licences: see the "
        "homepage of each source: " + "; ".join(f"{k} {v}" for k, v in HOMEPAGES.items()) + ".",
        "Columns: concept key, source, identifier, label that matched.",
    ]
    header.append("Licences as stated by OLS4 (/api/v2/ontologies/<id>): " + "; ".join(
        f"{k} {v[0]}" for k, v in licences.items()) + ". LOINC: see loinc_notice.txt.")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(f"# {h}\n" for h in header)
                   + "".join(f"#licence\t{k}\t{v[0]}\t{v[1]}\n" for k, v in licences.items())
                   + "".join("\t".join(row) + "\n" for row in found), encoding="utf-8")
    print(f"wrote {OUT} ({len(found)} rows)")


if __name__ == "__main__":
    main()
