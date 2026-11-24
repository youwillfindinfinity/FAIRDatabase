"""Read a CSV or TSV file into (header, rows) with hard limits, once.

Every failure is a ``TableError`` with a plain message: wrong extension, too big, too wide, too long,
too many cells, bad encoding, NUL bytes, oversized fields, rows that do not match the header.
"""
from __future__ import annotations

import csv
import os
from pathlib import Path

__all__ = ["TableError", "DEFAULT_MAX_BYTES", "DEFAULT_MAX_COLUMNS", "DEFAULT_MAX_ROWS",
           "DEFAULT_MAX_CELLS", "read_table"]

DEFAULT_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_COLUMNS = 5000
DEFAULT_MAX_ROWS = 200_000
DEFAULT_MAX_CELLS = 20_000_000          # rows x columns, so 200,000 x 5,000 cannot happen


class TableError(ValueError):
    """The file cannot be used; the message is plain language and safe to show."""


def _lines(fh):
    for line in fh:
        if "\x00" in line:
            raise TableError("The file contains NUL bytes, so it is not a text file. Save it as UTF-8 CSV.")
        yield line


def read_table(path, *, max_bytes=DEFAULT_MAX_BYTES, max_columns=DEFAULT_MAX_COLUMNS,
               max_rows=DEFAULT_MAX_ROWS, max_cells=DEFAULT_MAX_CELLS):
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in (".csv", ".tsv"):
        raise TableError("Only .csv and .tsv files are supported.")
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise TableError("The file could not be opened.") from exc
    if size > max_bytes:
        raise TableError(f"The file is {size} bytes; the limit is {max_bytes} bytes.")
    delimiter = "\t" if ext == ".tsv" else ","
    header, rows, cells = None, [], 0
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for row in csv.reader(_lines(fh), delimiter=delimiter, strict=True):
                if not any(row):
                    continue
                if header is None:
                    if len(row) > max_columns:
                        raise TableError(f"The file has more than {max_columns} columns.")
                    header = row
                    continue
                rows.append(row)
                cells += len(row)
                if len(rows) > max_rows:
                    raise TableError(f"The file has more than {max_rows} rows.")
                if cells > max_cells:
                    raise TableError(f"The file has more than {max_cells} cells (rows x columns).")
    except OSError as exc:
        raise TableError("The file could not be opened.") from exc
    except UnicodeDecodeError as exc:
        raise TableError("The file is not UTF-8 text; save it as UTF-8 CSV and try again.") from exc
    except csv.Error as exc:
        raise TableError(f"The file could not be read as a table ({exc}). Save it as UTF-8 CSV.") from exc
    if header is None:
        raise TableError("The file is empty.")
    if len(header) < 2:
        raise TableError("The file needs at least two columns (a patient ID and one data column).")
    if not rows:
        raise TableError("The file has no data rows.")
    bad = sum(1 for r in rows if len(r) != len(header))
    if bad:
        raise TableError(f"{bad} of {len(rows)} rows have a different number of values than the header; "
                         "nothing was dropped, fix the file and try again.")
    return header, rows
