"""fair_schema.sql: new tables only, cascade with the dataset, owner column everywhere, boot order (no database)."""
import inspect
import re
from pathlib import Path

import app as app_module

SQL = (Path(__file__).resolve().parents[2] / "fair_schema.sql").read_text(encoding="utf-8")
CODE = "\n".join(l for l in SQL.splitlines() if not l.strip().startswith("--"))


def test_it_creates_exactly_the_three_new_tables_if_missing():
    assert re.findall(r"CREATE TABLE IF NOT EXISTS (_fd\.\w+)", CODE) == ["_fd.fair_metadata", "_fd.fair_identifiers", "_fd.fair_scores"]
    assert "CREATE TABLE _fd" not in CODE


def test_it_alters_no_existing_object_and_grants_nothing():
    alters = re.findall(r"ALTER TABLE\s+(\S+)\s+([^;]+);", CODE)
    assert sorted(t for t, _ in alters) == ["_fd.fair_identifiers", "_fd.fair_metadata", "_fd.fair_scores"]
    assert all(rest.strip() == "ENABLE ROW LEVEL SECURITY" for _, rest in alters)
    assert not re.search(r"\b(DROP|TRUNCATE|UPDATE|INSERT)\b|\bDELETE FROM\b|GRANT|ALTER TYPE", CODE, re.I)


def test_every_table_goes_with_its_dataset_and_names_its_owner_and_every_index_is_idempotent():
    assert CODE.count("REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE") == 3
    assert CODE.count("owner_id") >= 3 + 3          # a column per table and an index per table
    for table in re.split(r"CREATE TABLE IF NOT EXISTS", CODE)[1:4]:
        assert "owner_id" in table.split(");")[0]
    assert all("IF NOT EXISTS" in l for l in CODE.splitlines() if "CREATE INDEX" in l)


def test_the_identifier_shape_and_score_range_are_enforced_by_the_database():
    assert "identifier ~ '^fairdb:[A-Z2-7]{20}$'" in CODE and "score BETWEEN 0 AND 100" in CODE
    assert "identifier  text        NOT NULL UNIQUE" in CODE


def test_row_rules_are_on_and_it_runs_after_the_standardisation_schema():
    assert CODE.count("ENABLE ROW LEVEL SECURITY") == 3
    src = inspect.getsource(app_module._apply_schema)
    assert src.index('"standardise_schema.sql"') < src.index('"fair_schema.sql"') < src.index('"demo_schema.sql"')
