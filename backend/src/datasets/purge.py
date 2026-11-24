"""Delete datasets of one owner: physical tables, catalogue rows and rows keyed by them.

The caller owns the transaction. Grants and demo markers go with the ``metadata_tables``
rows (ON DELETE CASCADE). FL tasks are not touched here; the FL plugins delete a guest's
tasks in their own purge hooks.
"""
from __future__ import annotations

import logging
import re

from .names import assert_safe_name

_log = logging.getLogger(__name__)

_CHUNK = re.compile(r"^[A-Za-z0-9_]+_p[0-9]+$")   # the loader and the upload create only <main>_pN

__all__ = ["drop_datasets", "drop_owned_datasets"]


def _physical_name(raw: str) -> str:
    """The table a catalogue name was created under, if it is safe to drop.

    The upload keeps ``-`` and ``.`` from file names and strips them when it creates the table, so
    those two are the only characters allowed to differ. The cleaned name must be ASCII-only and look
    like a chunk table (``<main>_pN``), so a catalogue row can never point a drop at a system table.
    """
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", raw or "")
    if not cleaned or set(raw) - set(cleaned) - {"-", "."} or not _CHUNK.match(cleaned):
        raise ValueError(f"refusing to drop a table named {raw!r}")
    return assert_safe_name(cleaned)


def _shared_with_other_owner(cur, owner_id, physical: str) -> bool:
    cur.execute(
        "SELECT 1 FROM _fd.metadata_tables o WHERE o.owner_id IS DISTINCT FROM %s "
        "AND regexp_replace(o.table_name, '[^A-Za-z0-9_]', '', 'g') = %s LIMIT 1",
        (owner_id, physical),
    )
    return cur.fetchone() is not None


def drop_datasets(cur, owner_id, main_tables, *, strict=True) -> int:
    """Drop the named datasets (by ``main_table``) that ``owner_id`` owns; returns how many.

    A table whose name fails validation raises ``ValueError`` when ``strict`` (the explicit drop);
    otherwise (guest purge) it is skipped with a warning. A table that another owner's row also
    cleans to is always skipped, together with its catalogue row and ``sample_metadata`` rows.
    """
    wanted = list(dict.fromkeys(main_tables))
    if not wanted:
        return 0
    cur.execute(
        "SELECT id, table_name, main_table FROM _fd.metadata_tables "
        "WHERE owner_id = %s AND main_table = ANY(%s) ORDER BY id",
        (owner_id, wanted),
    )
    done = []   # (row, physical name) that are dropped
    for row in cur.fetchall():
        try:
            physical = _physical_name(row[1])
        except ValueError:
            if strict:
                raise
            _log.warning("purge skipped catalogue row %s: unsafe table name", row[0])
            continue
        if _shared_with_other_owner(cur, owner_id, physical):
            _log.warning("purge skipped table %s: another owner has a table of the same cleaned name", physical)
            continue
        done.append((row, physical))
    if not done:
        return 0
    for _, name in done:
        cur.execute(f'DROP TABLE IF EXISTS _fd."{name}"')
    ids = [r[0] for r, _ in done]
    cur.execute("DELETE FROM _fd.sample_metadata WHERE parent_table = ANY(%s)", ([r[1] for r, _ in done],))
    cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
    if cur.fetchone()[0] is not None:
        cur.execute("DELETE FROM _fd.fl_epsilon_budget WHERE dataset_id = ANY(%s)", (ids,))
    cur.execute("DELETE FROM _fd.metadata_tables WHERE id = ANY(%s)", (ids,))
    return len({r[2] for r, _ in done})


def drop_owned_datasets(cur, owner_id) -> int:
    """Drop EVERY dataset the user owns. Only for temporary guest accounts.

    Rows with unsafe names are skipped (logged) so one bad row cannot block the purge for ever.
    """
    cur.execute("SELECT DISTINCT main_table FROM _fd.metadata_tables WHERE owner_id = %s", (owner_id,))
    return drop_datasets(cur, owner_id, [r[0] for r in cur.fetchall()], strict=False)
