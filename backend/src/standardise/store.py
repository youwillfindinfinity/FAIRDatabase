"""Database access for standardisation. Plain SQL strings (no psycopg2.sql objects), so a stub cursor can
answer them in tests; table and column names are validated before they are put into a string.

The caller owns the transaction. Every function that needs the new tables is only called after
``tables_ready`` said yes.
"""
from __future__ import annotations

import json
import logging
import re

from src.datasets import hidden, loader
from src.datasets.names import assert_safe_name

from .pipeline import Mapping

__all__ = ["TABLES", "DatasetProblem", "tables_ready", "own_dataset", "list_datasets", "version_row",
           "latest_version", "lock_dataset", "read_header", "read_dataset", "load_mappings", "save_mappings", "save_units", "create_version",
           "load_report", "MAX_ROWS", "MAX_CELLS"]

TABLES = ("_fd.dataset_versions", "_fd.std_mappings", "_fd.std_reports")
MAX_ROWS = 100_000
MAX_CELLS = 2_000_000
_log = logging.getLogger(__name__)
_SAFE = re.compile(r"^[A-Za-z0-9_]+$")


class DatasetProblem(ValueError):
    """The dataset cannot be standardised (too wide, too big, not found); the message is plain."""


def tables_ready(cur) -> bool:
    """True when all three tables exist and the app role may read and write them.

    Checked on every call, never cached: an admin may apply the SQL while the app runs. A table that
    exists but was not granted to the app role (a manual apply that skipped the GRANT) counts as missing.
    All four rights are needed, each checked on its own.
    """
    check = " AND ".join(f"has_table_privilege(to_regclass(%s), '{right}')"
                         for right in ("SELECT", "INSERT", "UPDATE", "DELETE"))   # one call per right: a list means ANY
    for name in TABLES:
        cur.execute(
            f"SELECT CASE WHEN to_regclass(%s) IS NULL THEN false ELSE ({check}) END",
            (name,) * 5,
        )
        row = cur.fetchone()
        if not (row and row[0]):
            return False
    return True


def own_dataset(cur, dataset_id, user_id):
    """The dataset row when ``user_id`` owns it (any chunk id of the dataset is accepted and becomes the id of its first chunk), else None."""
    cur.execute(
        "SELECT id, table_name, main_table, description, origin FROM _fd.metadata_tables "
        "WHERE owner_id = %s AND main_table = (SELECT main_table FROM _fd.metadata_tables WHERE id = %s AND owner_id = %s) "
        "ORDER BY id LIMIT 1",
        (user_id, dataset_id, user_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    return {"id": row[0], "table_name": row[1], "main_table": row[2], "description": row[3] or "", "origin": row[4] or ""}


def list_datasets(cur, user_id) -> list:
    """The user's datasets, one row each, with the id of a standardised version when there is one."""
    cur.execute(
        "SELECT DISTINCT ON (main_table) id, main_table, description FROM _fd.metadata_tables "
        "WHERE owner_id = %s ORDER BY main_table, id",
        (user_id,),
    )
    rows = [{"id": r[0], "main_table": r[1], "description": r[2] or ""} for r in cur.fetchall()]
    cur.execute(
        "SELECT source_dataset_id, max(dataset_id), count(*) FROM _fd.dataset_versions "
        "WHERE owner_id = %s AND kind = 'standardised' GROUP BY source_dataset_id",
        (user_id,),
    )
    versions = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    cur.execute("SELECT dataset_id FROM _fd.dataset_versions WHERE owner_id = %s", (user_id,))
    derived = {r[0] for r in cur.fetchall()}
    for r in rows:
        r["version_id"], r["versions"] = versions.get(r["id"], (None, 0))
        r["is_version"] = r["id"] in derived
    return rows


def version_row(cur, dataset_id):
    """(source_dataset_id, kind) when this dataset is itself a derived version, else None."""
    cur.execute("SELECT source_dataset_id, kind FROM _fd.dataset_versions WHERE dataset_id = %s", (dataset_id,))
    row = cur.fetchone()
    return (row[0], row[1]) if row else None


def latest_version(cur, source_dataset_id):
    cur.execute(
        "SELECT dataset_id FROM _fd.dataset_versions WHERE source_dataset_id = %s AND kind = 'standardised' "
        "ORDER BY id DESC LIMIT 1",
        (source_dataset_id,),
    )
    row = cur.fetchone()
    return row[0] if row else None


def _table_and_columns(cur, source, user_id):
    cur.execute(
        "SELECT table_name FROM _fd.metadata_tables WHERE main_table = %s AND owner_id = %s ORDER BY id",
        (source["main_table"], user_id),
    )
    tables = [r[0] for r in cur.fetchall()]
    if len(tables) != 1:
        raise DatasetProblem("Datasets wider than 1,200 columns cannot be standardised yet.")
    table = assert_safe_name(tables[0])
    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = '_fd' "
        "AND table_name = %s AND column_name <> 'rowid' ORDER BY ordinal_position",
        (table,),
    )
    names = [r[0] for r in cur.fetchall()]
    if len(names) < 2 or not all(_SAFE.match(n) for n in names):
        raise DatasetProblem("This dataset has no readable columns.")
    return table, names


def read_header(cur, source, user_id):
    """(patient_column, header) without reading any row."""
    _, names = _table_and_columns(cur, source, user_id)
    return names[0], names[1:]


def read_dataset(cur, source, user_id, max_rows=MAX_ROWS, max_cells=MAX_CELLS):
    """(patient_column, header, patients, rows): the stored values of a one-table dataset.

    ``patients`` is the stored patient key (a hash) of each row; ``rows`` are lists of text, one value
    per header column, in the same order. A dataset spread over several tables (more than 1,200
    columns), with more than ``max_rows`` rows or ``max_cells`` cells, is refused with a plain message.
    """
    table, names = _table_and_columns(cur, source, user_id)
    cols = ", ".join(f'"{n}"' for n in names)
    limit = min(int(max_rows), max_cells // len(names))
    cur.execute(f'SELECT {cols} FROM _fd."{table}" ORDER BY rowid LIMIT {limit + 1}')
    data = cur.fetchall()
    if len(data) > limit:
        if limit < max_rows:
            raise DatasetProblem(f"Datasets with more than {max_cells:,} cells (rows times columns) "
                                 "cannot be standardised yet.")
        raise DatasetProblem(f"Datasets with more than {max_rows:,} rows cannot be standardised yet.")
    patients = [str(r[0]) for r in data]
    rows = [["" if v is None else str(v) for v in r[1:]] for r in data]
    return names[0], names[1:], patients, rows


def load_mappings(cur, dataset_id) -> list:
    cur.execute(
        "SELECT column_name, concept_key, unit_ucum, code, code_label, source, verified FROM _fd.std_mappings "
        "WHERE dataset_id = %s ORDER BY column_name",
        (dataset_id,),
    )
    return [Mapping(r[0], r[1], r[2], r[3], r[4], r[5], bool(r[6])) for r in cur.fetchall()]


def save_mappings(cur, dataset_id, owner_id, mappings):
    """Replace the dataset's saved mapping with ``mappings``."""
    cur.execute("DELETE FROM _fd.std_mappings WHERE dataset_id = %s AND owner_id = %s", (dataset_id, owner_id))
    for m in mappings:
        cur.execute(
            "INSERT INTO _fd.std_mappings (dataset_id, column_name, concept_key, code, code_label, unit_ucum, "
            "source, verified, owner_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (dataset_id, m.column, m.concept, m.code, m.label, m.unit, m.source, m.verified, owner_id),
        )


def save_units(cur, dataset_id, owner_id, units):
    """Record the unit chosen for each column: ``units`` maps column name to a UCUM code."""
    for column, unit in units.items():
        cur.execute(
            "UPDATE _fd.std_mappings SET unit_ucum = %s, updated_at = now() "
            "WHERE dataset_id = %s AND column_name = %s AND owner_id = %s",
            (unit, dataset_id, column, owner_id),
        )


def lock_dataset(cur, dataset_id):
    """Hold a transaction-long lock for this dataset, so two standardisations of it run one after the other.
    Take it BEFORE reading the rows, so what is read is what the copy is built from."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"std:{dataset_id}",))


def create_version(cur, *, owner_id, source, patient_col, patients, outcome):
    """Write the standardised table as a new dataset, link it to ``source`` and store its report and
    dictionary. Returns the loader's ``CreatedDataset``. The source is not touched.

    ``patients`` holds the stored patient key of every row of the source. The keys are already
    pseudonymised at upload, so the copy keeps them exactly (``hash_ids=False``): later linkage between
    the original and the copy, and vertical learning, keep working. The version is flagged
    ``demo_hidden`` when the source is hidden demo data, so hiding does not depend on the source later.
    """
    lock_dataset(cur, source["id"])          # already held when the caller took it before reading
    rows = [[patients[i], *values] for i, values in zip(outcome.kept, outcome.rows)]
    cur.execute("SELECT table_name FROM _fd.metadata_tables WHERE main_table = %s AND owner_id = %s",
                (source["main_table"], owner_id))
    try:
        demo_hidden = hidden.hidden_from_strangers(cur, [r[0] for r in cur.fetchall()])
    except hidden.HiddenLookupError:
        _log.exception("could not tell whether the source is demo data; the copy is hidden to be safe")
        demo_hidden = True
    made = loader.create_owned_dataset(
        cur, owner_id=owner_id, name=f"{source['main_table']}_std", columns=outcome.header, rows=rows,
        patient_col=patient_col,
        description=("Standardised version. " + source["description"])[:500],
        origin=f"Standardisation of dataset {source['id']}", announce=False, hash_ids=False,
    )
    cur.execute(
        "INSERT INTO _fd.dataset_versions (dataset_id, source_dataset_id, kind, owner_id, demo_hidden) "
        "VALUES (%s, %s, 'standardised', %s, %s)",
        (made.dataset_id, source["id"], owner_id, demo_hidden),
    )
    cur.execute(
        "INSERT INTO _fd.std_reports (version_dataset_id, source_dataset_id, owner_id, report, dictionary) "
        "VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)",
        (made.dataset_id, source["id"], owner_id, json.dumps(outcome.report), json.dumps(outcome.dictionary)),
    )
    return made


def load_report(cur, version_dataset_id, owner_id):
    """(source_dataset_id, report, dictionary) of a version the user owns, or None."""
    cur.execute(
        "SELECT source_dataset_id, report, dictionary FROM _fd.std_reports "
        "WHERE version_dataset_id = %s AND owner_id = %s",
        (version_dataset_id, owner_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    report = row[1] if isinstance(row[1], dict) else json.loads(row[1])
    dictionary = row[2] if isinstance(row[2], list) else json.loads(row[2])
    return row[0], report, dictionary
