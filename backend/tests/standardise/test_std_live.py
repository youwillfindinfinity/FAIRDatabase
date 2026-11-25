"""Live: standardise a PFAS dataset against the real database, then remove everything it created.

Skips when the three standardise tables do not exist (the SQL has not been applied to this database).
Everything is keyed to a random owner id: datasets, mappings, versions and reports are removed in ``finally``.
"""
import uuid

import pytest

from app import get_db
from plugins.pipeline_demo.datasets import pfas
from src.datasets.loader import create_owned_dataset
from src.standardise import headers, pipeline, store
from src.standardise.pipeline import Mapping

SITE = next(s for s in pfas.build().sites if s.name == "Harbourview Clinic")


def scenario(db, owner, tables):
    """Create, standardise and check; every physical table made is appended to ``tables``."""
    with db.cursor() as cur:
        made = create_owned_dataset(cur, owner_id=owner, name="std_live_test", columns=list(SITE.columns),
                                    rows=[list(r) for r in SITE.rows], patient_col=SITE.patient_col, announce=False)
        tables.extend(made.chunk_tables)
    db.commit()

    with db.cursor() as cur:
        source = store.own_dataset(cur, made.dataset_id, owner)
        assert source and store.own_dataset(cur, made.dataset_id, str(uuid.uuid4())) is None
        pid, header, patients, data = store.read_dataset(cur, source, owner)
        assert len(data) == 400 and pid == "pat_no"
        mappings = [Mapping(c, s.concept, s.unit) for c, s in headers.suggest_columns(header).items()]
        store.save_mappings(cur, source["id"], owner, mappings)
        assert sorted(store.load_mappings(cur, source["id"]), key=lambda m: m.column) == sorted(mappings, key=lambda m: m.column)
        analysis = pipeline.analyse(header, data, mappings)
        outcome = pipeline.apply(analysis, mappings, {g.key: "missing" for g in analysis.groups.values()}, pid)
        version = store.create_version(cur, owner_id=owner, source=source, patient_col=pid, patients=patients,
                                       outcome=outcome)
        tables.extend(version.chunk_tables)
    db.commit()

    with db.cursor() as cur:
        assert store.version_row(cur, version.dataset_id) == (source["id"], "standardised")
        assert store.latest_version(cur, source["id"]) == version.dataset_id
        src_id, report, dictionary = store.load_report(cur, version.dataset_id, owner)
        assert src_id == source["id"] and report["rows_out"] == 400 and report["converted_values"] == 800
        assert any(d["column"] == "pfoa" and d["unit_ucum"] == "ng/mL" for d in dictionary)
        assert store.load_report(cur, version.dataset_id, str(uuid.uuid4())) is None
        cur.execute(f'SELECT count(*), count(*) FILTER (WHERE "pfoa" IS NULL) FROM _fd."{version.chunk_tables[0]}"')
        total, blank = cur.fetchone()
        assert total == 400 and blank == 6                       # the 6 negative PFOA values were set to NULL
        # the patient keys are the original stored keys, exactly (no second hash)
        cur.execute(f'SELECT "pat_no" FROM _fd."{version.chunk_tables[0]}" ORDER BY rowid')
        assert [r[0] for r in cur.fetchall()] == patients
        cur.execute("SELECT demo_hidden FROM _fd.dataset_versions WHERE dataset_id = %s", (version.dataset_id,))
        assert cur.fetchone()[0] is False                       # ordinary data, not demo data
        # the original is untouched: same rows, same values
        again = store.read_dataset(cur, source, owner)
        assert again[2:] == (patients, data)
        store.save_units(cur, source["id"], owner, {"PFOAnmolL": "ug/L"})
        assert next(m for m in store.load_mappings(cur, source["id"]) if m.column == "PFOAnmolL").unit == "ug/L"
        listed = {d["id"]: d for d in store.list_datasets(cur, owner)}
        assert listed[source["id"]]["version_id"] == version.dataset_id and not listed[source["id"]]["is_version"]
        assert listed[version.dataset_id]["is_version"]
    db.commit()


def test_standardise_end_to_end_and_clean_up(app):
    owner, tables = str(uuid.uuid4()), []
    with app.app_context():
        db = get_db()
        with db.cursor() as cur:
            if not store.tables_ready(cur):
                pytest.skip("the standardise tables do not exist (standardise_schema.sql not applied here)")
        try:
            scenario(db, owner, tables)
        finally:
            db.rollback()
            with db.cursor() as cur:
                for t in tables:
                    cur.execute(f'DROP TABLE IF EXISTS _fd."{t}"')
                cur.execute("DELETE FROM _fd.metadata_tables WHERE owner_id = %s", (owner,))
            db.commit()
        with db.cursor() as cur:
            for table in ("_fd.dataset_versions", "_fd.std_mappings", "_fd.std_reports"):
                cur.execute(f"SELECT count(*) FROM {table} WHERE owner_id = %s", (owner,))
                assert cur.fetchone()[0] == 0, table
