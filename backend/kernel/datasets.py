"""Dataset helpers for plugins: create a user's dataset safely, read an uploaded table.

``create_owned_dataset(cur, *, owner_id, name, columns, rows, patient_col, description,
origin)`` never writes into an existing table; the caller commits. Rows are
``[patient_id, *values]``. ``register_hidden_tables`` and friends hide tables from dataset lists;
``drop_datasets(cur, owner_id, main_tables)`` deletes the owner's named datasets (caller commits).
"""
from src.datasets.hidden import clear as clear_hidden_tables, filter_hidden, hidden_tables_for, register_hidden_tables
from src.datasets.purge import drop_datasets
from src.datasets.loader import CreatedDataset, DatasetNameError, create_owned_dataset
from src.datasets.reader import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_COLUMNS,
    DEFAULT_MAX_CELLS,
    DEFAULT_MAX_ROWS,
    TableError,
    read_table,
)

__all__ = [
    "drop_datasets",
    "clear_hidden_tables", "filter_hidden", "hidden_tables_for", "register_hidden_tables",
    "CreatedDataset", "DatasetNameError", "create_owned_dataset",
    "TableError", "read_table", "DEFAULT_MAX_BYTES", "DEFAULT_MAX_COLUMNS", "DEFAULT_MAX_ROWS", "DEFAULT_MAX_CELLS",
]
