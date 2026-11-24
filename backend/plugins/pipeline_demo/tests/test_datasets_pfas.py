"""The PFAS consortium dataset contains the problems it promises."""
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from plugins.pipeline_demo.datasets import generate, vocab
from plugins.pipeline_demo.tests._helpers import digest

BACKEND = str(Path(__file__).resolve().parents[3])


@pytest.fixture(scope="module")
def data():
    return generate.GENERATORS["pfas_consortium"]()


def col(site, name):
    return [r[1 + site.columns.index(name)] for r in site.rows]


def test_chebi_file_names_source_and_licence():
    head = "\n".join(l for l in (vocab.VOCAB_DIR / "pfas_chebi.tsv").read_text(encoding="utf-8").splitlines()
                     if l.startswith("#"))
    assert "Source:" in head and "Licence:" in head
    assert {r[0]: r[1] for r in vocab.read_table("pfas_chebi.tsv")} == {"PFOA": "CHEBI:35549", "PFOS": "CHEBI:39421"}


def test_sites_and_counts(data):
    assert [s.role for s in data.sites] == ["main", "main", "main", "held_back"]
    assert [len(s.rows) for s in data.sites] == [400, 400, 400, 150]
    assert [s.name for s in data.sites][:2] == ["St. Elara Hospital", "Ridgeway Medical Centre"]


def test_files_are_written_at_the_documented_paths(tmp_path, data):
    paths = generate.materialise("pfas_consortium", root=tmp_path)
    assert [p.relative_to(tmp_path).as_posix() for p in paths] == [
        "pfas_consortium/st_elara_hospital.csv",
        "pfas_consortium/ridgeway_medical_centre.csv",
        "pfas_consortium/harbourview_clinic.csv",
        "pfas_consortium/northgate_hospital.csv",
    ]
    for site, path in zip(data.sites, paths):
        assert path.read_bytes() == generate.csv_bytes(site)


def test_units_differ_per_hospital(data):
    elara, ridgeway, harbour, _ = data.sites
    assert "pfoa (ng/ml)" in elara.columns
    assert "PFOA_serum" in ridgeway.columns and set(col(ridgeway, "conc_unit")) == {"ug/L"}
    assert "PFOA nmol/L" in harbour.columns
    ratio = np.median([float(v) for v in col(harbour, "PFOA nmol/L")]) / \
        np.median([float(v) for v in col(elara, "pfoa (ng/ml)")])
    assert 2.0 < ratio < 2.9   # 1000 / 414.06 = 2.41


def test_negative_concentrations_in_every_main_site(data):
    for site, name in zip(data.sites[:3], ["pfoa (ng/ml)", "PFOA_serum", "PFOA nmol/L"]):
        assert any(float(v) < 0 for v in col(site, name)), site.name


def test_mixed_date_formats(data):
    harbour = data.sites[2]
    patterns = {"dmy": r"^\d{2}-\d{2}-\d{4}$", "ymd": r"^\d{4}/\d{2}/\d{2}$", "mon": r"^\d{2} [A-Z][a-z]{2} \d{4}$"}
    found = {k for k, p in patterns.items() if any(re.match(p, v) for v in col(harbour, "BirthDate"))}
    assert len(found) >= 2
    assert all(re.match(patterns["dmy"], v) for v in col(data.sites[0], "mother_birth_date"))


def test_postcodes_are_dutch_format(data):
    for site in data.sites:
        name = [c for c in site.columns if c.lower() in ("postcode", "zip")][0]
        assert all(re.match(r"^\d{4} [A-Z]{2}$", v) for v in col(site, name))


def test_only_fictional_names(data):
    first, last = set(vocab.first_names()), set(vocab.last_names())
    for site in data.sites:
        name = [c for c in site.columns if c.lower() in ("mother_name", "name")][0]
        for v in col(site, name):
            f, l = v.split(" ")
            assert f in first and l in last


def test_synthetic_association_between_pfoa_and_shannon(data):
    site = data.sites[0]
    pfoa = np.log([float(v) for v in col(site, "pfoa (ng/ml)") if float(v) > 0])
    sh = [float(s) for s, v in zip(col(site, "infant_shannon_12m"), col(site, "pfoa (ng/ml)")) if float(v) > 0]
    assert np.corrcoef(pfoa, sh)[0, 1] < -0.2


def test_patient_ids_are_unique_per_site(data):
    for site in data.sites:
        ids = [r[0] for r in site.rows]
        assert len(set(ids)) == len(ids)


def test_same_bytes_on_a_second_call():
    a = generate.GENERATORS["pfas_consortium"]()
    b = generate.GENERATORS["pfas_consortium"]()
    assert digest(a.sites) == digest(b.sites)


def test_same_bytes_in_a_fresh_process(data):
    code = (
        "import sys, hashlib; sys.path.insert(0, %r);"
        "from plugins.pipeline_demo.datasets import generate;"
        "d = generate.GENERATORS['pfas_consortium']();"
        "h = hashlib.sha256();"
        "[h.update(generate.csv_bytes(s)) for s in d.sites];"
        "print(h.hexdigest())" % BACKEND
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd="/", env={"PYTHONHASHSEED": "random", "PATH": ""}).stdout.strip()
    assert out == digest(data.sites)
