"""standardise_schema.sql: new tables only, idempotent, in the boot order (no database)."""
import inspect
import re
from pathlib import Path

import app as app_module

SQL = (Path(__file__).resolve().parents[2] / "standardise_schema.sql").read_text(encoding="utf-8")
CODE = "\n".join(line for line in SQL.splitlines() if not line.strip().startswith("--"))


def test_it_creates_exactly_the_three_new_tables_if_missing():
    created = re.findall(r"CREATE TABLE IF NOT EXISTS (_fd\.\w+)", CODE)
    assert created == ["_fd.dataset_versions", "_fd.std_mappings", "_fd.std_reports"]
    assert "CREATE TABLE _fd" not in CODE


def test_it_alters_no_existing_object():
    alters = re.findall(r"ALTER TABLE\s+(\S+)\s+([^;]+);", CODE)
    assert sorted(t for t, _ in alters) == ["_fd.dataset_versions", "_fd.std_mappings", "_fd.std_reports"]
    assert all(rest.strip() == "ENABLE ROW LEVEL SECURITY" for _, rest in alters)
    assert not re.search(r"\b(DROP|TRUNCATE|UPDATE|INSERT)\b|\bDELETE FROM\b", CODE, re.I)
    assert "ALTER TYPE" not in CODE


def test_every_index_is_if_not_exists_and_rows_deleted_with_their_dataset():
    assert all("IF NOT EXISTS" in line for line in CODE.splitlines() if "CREATE INDEX" in line)
    assert CODE.count("ON DELETE CASCADE") == 3          # a dropped dataset takes its link, mappings and report along
    assert CODE.count("ON DELETE SET NULL") == 1         # deleting the original keeps the copy
    assert "demo_hidden" in CODE and "verified" in CODE


def test_row_rules_are_on_and_nothing_is_granted():
    assert CODE.count("ENABLE ROW LEVEL SECURITY") == 3
    assert "GRANT" not in CODE


def test_it_is_applied_at_boot_after_the_guest_schema_and_before_the_demo_schema():
    src = inspect.getsource(app_module._apply_schema)
    assert src.index('"guest_schema.sql"') < src.index('"standardise_schema.sql"') < src.index('"demo_schema.sql"')
