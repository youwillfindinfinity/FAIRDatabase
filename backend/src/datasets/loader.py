"""Create a dataset that belongs to one user, without ever touching someone else's table.

Unlike the upload route, the table name always ends in 8 random hex characters and is
refused if anything of that name exists. Rows are lists ``[patient_id, *values]`` matching
``[patient_col, *columns]``. The caller commits. After success an ``intake.dataset_loaded``
trace event is emitted (a no-op outside a demo session; pass ``announce=False`` for a dataset
derived from one that was already loaded; ``hash_ids=False`` when the first column already holds
stored keys); the demo records it after the
request, so the caller must commit before the response is built.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from kernel import trace
from src.dashboard import helpers as h

from .names import chunk_table_names, names_in_use, slugify

__all__ = ["CreatedDataset", "DatasetNameError", "create_owned_dataset", "clean_columns"]

ATTEMPTS = 3
CHUNK = 1200


class DatasetNameError(RuntimeError):
    pass


@dataclass(frozen=True)
class CreatedDataset:
    dataset_id: int            # _fd.metadata_tables.id of the first chunk table
    table_name: str            # the dataset's main name (without _p1)
    chunk_tables: list = field(default_factory=list)


def clean_columns(patient_col, columns):
    """Cleaned patient column and column names; ValueError when they would collide."""
    patient = h._clean_identifier(patient_col)
    if not patient:
        raise ValueError("The patient ID column name is empty after cleaning.")
    cleaned = [h._clean_identifier(c) for c in columns]
    if not columns:
        raise ValueError("A dataset needs at least one data column.")
    seen = {patient, "rowid"}
    for original, c in zip(columns, cleaned):
        if not c:
            raise ValueError(f"Column {original!r} has no usable characters.")
        if c in seen:
            raise ValueError(f"Column {original!r} clashes with another column or a reserved name.")
        seen.add(c)
    return patient, cleaned


def create_owned_dataset(cur, *, owner_id, name, columns, rows, patient_col,
                         description="", origin="", announce=True, hash_ids=True) -> CreatedDataset:
    patient, cols = clean_columns(patient_col, columns)
    if not rows:
        raise ValueError("A dataset needs at least one row.")
    width = len(cols) + 1
    for i, row in enumerate(rows):
        if len(row) != width:
            raise ValueError(f"Row {i + 1} has {len(row)} values; expected {width}.")
    chunks = h.file_chunk_columns(cols, CHUNK)
    slug = slugify(name)
    h.pg_ensure_schema_and_metadata(cur, "fd")
    for _ in range(ATTEMPTS):
        main = f"{slug}_{secrets.token_hex(4)}"
        if not names_in_use(cur, main, len(chunks)):
            break
    else:
        raise DatasetNameError("Could not find a free dataset name; please try again.")
    ids, tables = [], chunk_table_names(main, len(chunks))
    for i, (table, chunk) in enumerate(zip(tables, chunks)):
        h.pg_create_data_table(cur, "fd", table, chunk, patient)
        h.pg_insert_metadata(cur, "fd", table, main, description, origin, owner_id=owner_id)
        cur.execute(
            "SELECT id FROM _fd.metadata_tables WHERE table_name = %s ORDER BY id DESC LIMIT 1",
            (table,),
        )
        ids.append(cur.fetchone()[0])
        h.pg_insert_data_rows(cur, "fd", table, patient, rows, chunk, i, hash_ids=hash_ids)
    if announce:      # False for a dataset derived from one already loaded (standardisation)
        trace.emit(
            "intake.dataset_loaded",
            plain=f"Loaded your data: {len(rows)} rows and {width} columns.",     # never the file or dataset name
            technical={"dataset_id": ids[0], "rows": len(rows), "columns": width},
            pillar="intake",
        )
    return CreatedDataset(dataset_id=ids[0], table_name=main, chunk_tables=tables)
