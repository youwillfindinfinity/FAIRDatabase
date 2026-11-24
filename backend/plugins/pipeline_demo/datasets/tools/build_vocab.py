"""Build the vocabulary files that carry external identifiers. Run by hand:

    python3 build_vocab.py pfas
    python3 build_vocab.py taxa            # reads taxa_names.txt
    python3 build_vocab.py metabolites     # reads metabolite_names.txt
    python3 build_vocab.py genes           # downloads the HGNC complete set

Every name is looked up in EBI OLS4 by exact label; a name with no unique exact match is
reported and the file is NOT written, so nothing unverified ends up in it.
"""
import csv
import datetime
import hashlib
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOCAB = HERE.parent / "vocab"
OLS = "https://www.ebi.ac.uk/ols4/api/search"
HGNC = "https://storage.googleapis.com/public-download-files/hgnc/tsv/tsv/hgnc_complete_set.txt"
TODAY = datetime.date.today().isoformat()


def lookup(label, ontology):
    q = urllib.parse.urlencode({"q": label, "ontology": ontology, "exact": "true", "type": "class",
                                "rows": 5, "fieldList": "obo_id,label"})
    with urllib.request.urlopen(f"{OLS}?{q}", timeout=30) as r:
        docs = json.load(r)["response"]["docs"]
    docs = [d for d in docs if d["label"].lower() == label.lower()]
    return docs[0]["obo_id"] if len(docs) == 1 else None


def resolve(names, ontology):
    found, missing = [], []
    for name in names:
        obo = lookup(name, ontology)
        (found if obo else missing).append((name, obo) if obo else name)
    if missing:
        sys.exit(f"{len(missing)} names have no unique exact match in {ontology}: {missing}")
    return found


def names_from(path):
    return [l.strip() for l in (HERE / path).read_text(encoding="utf-8").splitlines() if l.strip()]


def write(path, header_lines, rows):
    text = "".join(f"# {h}\n" for h in header_lines) + "".join("\t".join(r) + "\n" for r in rows)
    (VOCAB / path).write_text(text, encoding="utf-8")
    print(f"wrote {VOCAB / path} ({len(rows)} rows)")


def main(what):
    if what == "pfas":
        masses = {"perfluorooctanoic acid": ("PFOA", "414.06"),
                  "perfluorooctane-1-sulfonic acid": ("PFOS", "500.13")}
        rows = [(masses[n][0], obo, masses[n][1]) for n, obo in resolve(masses, "chebi")]
        write("pfas_chebi.tsv", [
            f"Source: ChEBI via EBI OLS4 (https://www.ebi.ac.uk/ols4/), identifiers looked up on {TODAY}; "
            "average masses from the ChEBI entries.",
            "Licence: ChEBI is CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).",
            "Columns: short name, ChEBI ID, molar mass in g/mol."], rows)
    elif what == "taxa":
        rows = [(n, obo.split(":")[1]) for n, obo in resolve(names_from("taxa_names.txt"), "ncbitaxon")]
        write("taxa.tsv", [
            f"Source: NCBI Taxonomy via EBI OLS4 (https://www.ebi.ac.uk/ols4/), identifiers looked up on {TODAY}.",
            "Licence: NCBI Taxonomy data is in the public domain (NCBI data usage policy); this file lists identifiers only.",
            "Columns: taxon name, NCBI Taxonomy ID."], rows)
    elif what == "metabolites":
        rows = list(resolve(names_from("metabolite_names.txt"), "chebi"))
        write("metabolites.tsv", [
            f"Source: ChEBI via EBI OLS4 (https://www.ebi.ac.uk/ols4/), identifiers looked up on {TODAY}.",
            "Licence: ChEBI is CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).",
            "Columns: metabolite name, ChEBI ID."], [(n, o) for n, o in rows])
    elif what == "genes":
        with urllib.request.urlopen(HGNC, timeout=120) as r:
            raw = r.read()
        digest = hashlib.sha256(raw).hexdigest()
        reader = csv.DictReader(raw.decode("utf-8").splitlines(), delimiter="\t")
        symbols = sorted({row["symbol"] for row in reader
                          if row["locus_group"] == "protein-coding gene" and row["status"] == "Approved"
                          and re.fullmatch(r"[A-Z][A-Z0-9]*", row["symbol"])})
        step = len(symbols) // 1500
        picked = symbols[::step][:1500]
        assert len(picked) == 1500, len(picked)
        header = [f"Source: HGNC complete set ({HGNC}), downloaded {TODAY}, sha256 {digest}.",
                  f"Selection: approved protein-coding symbols made of capital letters and digits only, sorted; "
                  f"every {step}th of {len(symbols)}, first 1500 (spread across the alphabet).",
                  "Licence: CC0 1.0 (HGNC data policy)."]
        (VOCAB / "hgnc_symbols.txt").write_text(
            "".join(f"# {h}\n" for h in header) + "".join(s + "\n" for s in picked), encoding="utf-8")
        print(f"wrote {VOCAB / 'hgnc_symbols.txt'} (1500 symbols)")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
