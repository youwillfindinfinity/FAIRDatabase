"""Table names for datasets: slugs, chunk names and the "already in use" check.

A dataset has one logical name (``main_table``) and one physical table per block of
1,200 columns, ``<main>_p1``, ``<main>_p2``, ... (the same naming ``/dashboard/upload`` uses).
"""
from __future__ import annotations

import re

from src.dashboard.helpers import _clean_identifier

__all__ = ["MAX_SLUG", "slugify", "chunk_table_names", "names_in_use", "assert_safe_name"]

MAX_SLUG = 40
_SAFE = re.compile(r"^[A-Za-z0-9_]+$")


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")[:MAX_SLUG].strip("_")
    return slug or "dataset"


def chunk_table_names(main_table: str, chunk_count: int) -> list[str]:
    return [f"{main_table}_p{i + 1}" for i in range(chunk_count)]


def assert_safe_name(name: str) -> str:
    if not _SAFE.match(name or ""):
        raise ValueError(f"unsafe table name {name!r}")
    return name


def names_in_use(cur, main_table: str, chunk_count: int) -> list[str]:
    """Names among ``main_table`` and its chunk tables that already exist as a physical
    table in ``_fd`` or as a ``metadata_tables`` row (``table_name`` or ``main_table``).

    Physical tables are created under the cleaned name, so both spellings are checked.
    """
    candidates = [main_table, *chunk_table_names(main_table, chunk_count)]
    taken = []
    for name in candidates:
        cleaned = _clean_identifier(name)
        cur.execute("SELECT to_regclass(%s)", (f'_fd."{assert_safe_name(cleaned)}"',))
        if cur.fetchone()[0] is not None:
            taken.append(name)
    both = list({*candidates, *(_clean_identifier(c) for c in candidates)})
    cur.execute(
        "SELECT table_name FROM _fd.metadata_tables WHERE table_name = ANY(%s) OR main_table = %s",
        (both, main_table),
    )
    taken += [r[0] for r in cur.fetchall() if r[0] not in taken]
    return taken
