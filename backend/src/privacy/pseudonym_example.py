"""One stored pseudonym next to the identifier it came from, for the demo drawer. Owner-scoped, core side.

The matcher (``pseudonym.matches``) can say which algorithm turns a given identifier into a stored value, which makes it
a way to test guesses against the key. It therefore stays inside the core: plugins get this one function through
``kernel.privacy``, which looks only at the CALLER'S OWN table, only at its first row, and only for the identifier the caller
already holds. The key itself never leaves ``pseudonym.py``.
"""
from __future__ import annotations

from src.dashboard.helpers import _clean_identifier

from . import pseudonym

__all__ = ["stored_example"]


def stored_example(cur, owner_id, first_table, patient_header, before):
    """``(algorithm name, stored value)`` for the owner's first patient row, or None.

    ``patient_header`` is the patient column as the file calls it; the platform's own name cleaning is applied to it (and
    the table name must already be clean). None when the table is not the owner's, has no row, or its first stored value is
    not the pseudonym of ``before`` under the current key (a table written under another key shows nothing).
    """
    table = _clean_identifier(str(first_table))
    column = _clean_identifier(str(patient_header))
    if not table or table != first_table or not column:
        return None
    cur.execute(f'SELECT t."{column}" FROM _fd."{table}" t WHERE EXISTS '
                "(SELECT 1 FROM _fd.metadata_tables m WHERE m.table_name = %s AND m.owner_id = %s) "
                "ORDER BY t.rowid LIMIT 1", (table, owner_id))
    row = cur.fetchone()
    if not row:
        return None
    algorithm = pseudonym.matches(before, row[0])
    return None if algorithm is None else (algorithm, row[0])
