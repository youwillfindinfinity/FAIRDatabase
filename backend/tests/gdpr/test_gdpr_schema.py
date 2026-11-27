"""gdpr_schema.sql: new tables only, cascade with the dataset, an owner everywhere, no values, boot order (no database)."""
import inspect
import re
from pathlib import Path

import app as app_module

SQL = (Path(__file__).resolve().parents[2] / "gdpr_schema.sql").read_text(encoding="utf-8")
CODE = "\n".join(l for l in SQL.splitlines() if not l.strip().startswith("--"))


def test_it_creates_exactly_the_three_new_tables_if_missing():
    assert re.findall(r"CREATE TABLE IF NOT EXISTS (_fd\.\w+)", CODE) == [
        "_fd.gdpr_assessments", "_fd.gdpr_protections", "_fd.gdpr_noise_runs"]
    assert "CREATE TABLE _fd" not in CODE


def test_it_alters_no_existing_object_and_grants_nothing():
    alters = re.findall(r"ALTER TABLE\s+(\S+)\s+([^;]+);", CODE)
    assert sorted(t for t, _ in alters) == ["_fd.gdpr_assessments", "_fd.gdpr_noise_runs", "_fd.gdpr_protections"]
    assert all(rest.strip() == "ENABLE ROW LEVEL SECURITY" for _, rest in alters)
    assert not re.search(r"\b(DROP|TRUNCATE|UPDATE|INSERT)\b|\bDELETE FROM\b|GRANT|ALTER TYPE", CODE, re.I)


def test_every_table_goes_with_its_dataset_names_its_owner_and_every_index_is_idempotent():
    assert CODE.count("REFERENCES _fd.metadata_tables(id) ON DELETE CASCADE") == 3
    assert CODE.count("ON DELETE SET NULL") == 1                      # deleting the source keeps the protected copy
    for table in re.split(r"CREATE TABLE IF NOT EXISTS", CODE)[1:4]:
        assert "owner_id" in table.split(");")[0]
    assert all("IF NOT EXISTS" in l for l in CODE.splitlines() if "CREATE INDEX" in l)


def test_the_tables_hold_counts_and_parameters_only_and_enforce_ranges():
    assert "epsilon > 0 AND epsilon <= 10" in CODE and re.search(r"k_target\s+smallint\s+NOT NULL CHECK \(k_target BETWEEN 2 AND 50\)", CODE)
    assert "jsonb_typeof(qi_columns) = 'array'" in CODE
    for forbidden in ("patient", "name_value", "birth", "postcode text", "value text"):
        assert forbidden not in CODE.replace("patient_dataset", "")


def test_row_rules_are_on_and_it_runs_after_the_fair_schema_and_before_the_demo_schema():
    assert CODE.count("ENABLE ROW LEVEL SECURITY") == 3
    src = inspect.getsource(app_module._apply_schema)
    assert src.index('"fair_schema.sql"') < src.index('"gdpr_schema.sql"') < src.index('"demo_schema.sql"')
