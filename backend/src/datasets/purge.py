"""Delete datasets of one owner: physical tables, catalogue rows and rows keyed by them.

The caller owns the transaction. Grants and demo markers go with the ``metadata_tables``
rows (ON DELETE CASCADE). FL tasks are not touched here; the FL plugins delete a guest's
tasks in their own purge hooks.
"""
from __future__ import annotations

from src.dashboard.helpers import _clean_identifier

from .names import assert_safe_name

__all__ = ["drop_datasets", "drop_owned_datasets"]


def _physical_name(raw: str) -> str:
    """The table a catalogue name was created under (``_clean_identifier``), if it is safe.

    The upload keeps ``-`` and ``.`` from file names and strips them when it creates the table, so
    those two are the only characters allowed to differ. Anything else (quotes, spaces, semicolons),
    or a name with nothing left after cleaning, is refused.
    """
    cleaned = _clean_identifier(raw)
    if not cleaned or set(raw) - set(cleaned) - {"-", "."}:
        raise ValueError(f"refusing to drop a table named {raw!r}")
    return assert_safe_name(cleaned)


def drop_datasets(cur, owner_id, main_tables) -> int:
    """Drop the named datasets (by ``main_table``) that ``owner_id`` owns; returns how many."""
    wanted = list(dict.fromkeys(main_tables))
    if not wanted:
        return 0
    cur.execute(
        "SELECT id, table_name, main_table FROM _fd.metadata_tables "
        "WHERE owner_id = %s AND main_table = ANY(%s) ORDER BY id",
        (owner_id, wanted),
    )
    rows = cur.fetchall()
    if not rows:
        return 0
    physical = [_physical_name(r[1]) for r in rows]
    for name in physical:
        cur.execute(f'DROP TABLE IF EXISTS _fd."{name}"')
    ids = [r[0] for r in rows]
    cur.execute("DELETE FROM _fd.sample_metadata WHERE parent_table = ANY(%s)", ([r[1] for r in rows],))
    cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
    if cur.fetchone()[0] is not None:
        cur.execute("DELETE FROM _fd.fl_epsilon_budget WHERE dataset_id = ANY(%s)", (ids,))
    cur.execute("DELETE FROM _fd.metadata_tables WHERE id = ANY(%s)", (ids,))
    return len({r[2] for r in rows})


def drop_owned_datasets(cur, owner_id) -> int:
    """Drop EVERY dataset the user owns. Only for temporary guest accounts."""
    cur.execute("SELECT DISTINCT main_table FROM _fd.metadata_tables WHERE owner_id = %s", (owner_id,))
    return drop_datasets(cur, owner_id, [r[0] for r in cur.fetchall()])
