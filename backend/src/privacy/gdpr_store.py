"""Database access for the GDPR pages. Plain SQL strings, so a stub cursor can answer them in tests. The caller owns the
transaction. Every query is keyed by the owner as well as the dataset: nothing here returns another user's row.

Stored here: counts, parameters and column names, never a data value. Datasets are read through the standardisation
store (one table, at most ``MAX_ROWS`` rows).
"""
from __future__ import annotations

import json
import logging
import math

import psycopg2

from src.datasets import hidden, loader
from src.standardise import store as std_store

__all__ = ["TABLES", "MAX_ROWS", "GdprProblem", "EraseIncomplete", "tables_ready", "read", "own_dataset",
           "save_assessment", "last_assessment", "existing_protection", "create_protected", "protection", "latest_protections",
           "lineage_budgets", "charge_budgets", "BUDGET_TOLERANCE", "save_noise_run", "assert_erased", "purge_owner_rows", "assert_owner_clear",
           "purge_owner_audit"]

TABLES = ("_fd.gdpr_assessments", "_fd.gdpr_protections", "_fd.gdpr_noise_runs")
AUDIT_TABLE = "_fd.plugin_audit"
BUDGET_TOLERANCE = 1e-9      # ten charges of 0.1 against 1.0 must all fit: 0.1 added ten times is 0.9999999999999999
MAX_ROWS = 20_000
_log = logging.getLogger(__name__)


class GdprProblem(ValueError):
    """The dataset cannot be assessed or protected here; the message is a fixed plain sentence."""


BUDGET_UNREADABLE = "The privacy budget of this dataset cannot be checked right now, so nothing was released."


class EraseIncomplete(RuntimeError):
    """GDPR rows that should be gone are still there; the surrounding deletion must stop and roll back."""


def _has_rights(cur, name, rights) -> bool:
    """True when ``name`` exists and the app role holds every one of ``rights`` on it; each right is checked on its own
    and the checks are joined with AND (one call with a list of rights would mean ANY of them)."""
    check = " AND ".join(f"has_table_privilege(to_regclass(%s), '{right}')" for right in rights)
    cur.execute(f"SELECT CASE WHEN to_regclass(%s) IS NULL THEN false ELSE ({check}) END", (name,) * (len(rights) + 1))
    row = cur.fetchone()
    return bool(row and row[0])


def tables_ready(cur) -> bool:
    """True when the three tables exist and the app role holds SELECT, INSERT, UPDATE and DELETE on each, the audit table
    can be written, read and purged (INSERT, SELECT, DELETE), and the standardisation tables (versions) are ready too."""
    for name in TABLES:
        if not _has_rights(cur, name, ("SELECT", "INSERT", "UPDATE", "DELETE")):
            return False
    if not _has_rights(cur, AUDIT_TABLE, ("SELECT", "INSERT", "DELETE")):
        return False
    return std_store.tables_ready(cur)


def own_dataset(cur, dataset_id, owner_id):
    return std_store.own_dataset(cur, dataset_id, owner_id)


def read(cur, source, owner_id):
    """``(patient_column, header, patients, rows)``; GdprProblem when the dataset is too big or spread over tables."""
    try:
        return std_store.read_dataset(cur, source, owner_id, max_rows=MAX_ROWS)
    except std_store.DatasetProblem:
        raise GdprProblem("This dataset is too large or too wide to assess here (one table, at most "
                          f"{MAX_ROWS:,} rows).") from None


def _lock(cur, dataset_id):
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"gdpr:{int(dataset_id)}",))


def _list(value):
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, list) else []


def save_assessment(cur, dataset_id, owner_id, risk, qi, sensitive, p29):
    cur.execute(
        "INSERT INTO _fd.gdpr_assessments (dataset_id, owner_id, qi_columns, sensitive_columns, rows_total, classes, k, "
        "unique_rows, at_risk, k_target, p29, histogram) VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
        (dataset_id, owner_id, json.dumps(list(qi)), json.dumps(list(sensitive)), risk.rows, risk.classes, risk.k,
         risk.unique, risk.at_risk, risk.k_target, p29, json.dumps([list(h) for h in risk.histogram])))


def last_assessment(cur, dataset_id, owner_id):
    """The latest assessment of this dataset as a dict, or None."""
    cur.execute(
        "SELECT qi_columns, sensitive_columns, rows_total, classes, k, unique_rows, at_risk, k_target, p29, histogram, "
        "created_at FROM _fd.gdpr_assessments WHERE dataset_id = %s AND owner_id = %s ORDER BY id DESC LIMIT 1",
        (dataset_id, owner_id))
    r = cur.fetchone()
    if not r:
        return None
    try:
        return {"qi": [str(c) for c in _list(r[0])], "sensitive": [str(c) for c in _list(r[1])], "rows": r[2],
                "classes": r[3], "k": r[4], "unique": r[5], "at_risk": r[6], "k_target": r[7],
                "p29": None if r[8] is None else float(r[8]),
                "histogram": tuple((int(s), int(p)) for s, p in _list(r[9])), "at": r[10]}
    except (TypeError, ValueError):
        _log.error("a stored assessment of dataset %s could not be read", dataset_id)
        return None


def create_protected(cur, *, owner_id, source, patient_col, header, rows, patients, keep, plan, dropped, k_target,
                     k_achieved, classes, p29_before, p29_after, sensitive=()):
    """Write the protected table as a new dataset version of ``source``.

    ``rows`` are the output rows (strings; "" becomes NULL) for the rows where ``keep`` is True, in order; ``patients``
    holds the stored patient key of every source row. The keys are kept exactly (``hash_ids=False``): they were
    pseudonymised at upload and linkage between the versions must keep working. The version is flagged ``demo_hidden``
    like a standardised copy is (fail closed: hidden when that cannot be told). The source is not touched.
    """
    if len(keep) != len(patients) or len(rows) != sum(1 for kp in keep if kp):
        raise ValueError("the output rows must match the rows kept from the source")
    _lock(cur, source["id"])
    cur.execute("SELECT table_name FROM _fd.metadata_tables WHERE main_table = %s AND owner_id = %s",
                (source["main_table"], owner_id))
    try:
        demo_hidden = hidden.hidden_from_strangers(cur, [r[0] for r in cur.fetchall()])
    except hidden.HiddenLookupError:
        _log.error("could not tell whether the source is demo data; the protected copy is hidden to be safe")
        demo_hidden = True
    kept_patients = [p for p, kp in zip(patients, keep) if kp]
    table_rows = [[p, *[(v if v != "" else None) for v in r]] for p, r in zip(kept_patients, rows)]
    made = loader.create_owned_dataset(
        cur, owner_id=owner_id, name=f"{source['main_table']}_prot", columns=header, rows=table_rows,
        patient_col=patient_col, description=("Protected version. " + source["description"])[:500],
        origin=f"Protection of dataset {source['id']}", announce=False, hash_ids=False)
    cur.execute(
        "INSERT INTO _fd.dataset_versions (dataset_id, source_dataset_id, kind, owner_id, demo_hidden) "
        "VALUES (%s, %s, 'protected', %s, %s)", (made.dataset_id, source["id"], owner_id, demo_hidden))
    cur.execute(
        "INSERT INTO _fd.gdpr_protections (protected_dataset_id, source_dataset_id, owner_id, plan, dropped_columns, "
        "k_target, k_achieved, rows_in, rows_suppressed, classes, p29_before, p29_after, sensitive_columns) "
        "VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
        (made.dataset_id, source["id"], owner_id, json.dumps(plan), json.dumps(list(dropped)), k_target, k_achieved,
         len(patients), len(patients) - len(kept_patients), classes, p29_before, p29_after,
         json.dumps(sorted(sensitive))))
    return made


def existing_protection(cur, source_id, owner_id, plan, k_target, sensitive=()):
    """The protected copy of ``source_id`` made with exactly this plan (the quasi-identifiers and their levels), k and
    sensitive columns, or None. Another sensitive choice is another copy: its P(29) differs.

    Takes the source's transaction lock first, so two requests for the same plan (a double click) run one after the
    other: the second sees the first one's copy once it is committed and returns it instead of making another."""
    _lock(cur, source_id)
    cur.execute("SELECT max(protected_dataset_id) FROM _fd.gdpr_protections WHERE source_dataset_id = %s AND owner_id = %s "
                "AND k_target = %s AND plan = %s::jsonb AND sensitive_columns = %s::jsonb",
                (source_id, owner_id, k_target, json.dumps(plan), json.dumps(sorted(sensitive))))
    r = cur.fetchone()
    return r[0] if r and r[0] is not None else None


def protection(cur, dataset_id, owner_id):
    """What was done to a protected version the owner has, as a dict, or None."""
    cur.execute(
        "SELECT source_dataset_id, plan, dropped_columns, k_target, k_achieved, rows_in, rows_suppressed, classes, "
        "p29_before, p29_after, created_at FROM _fd.gdpr_protections WHERE protected_dataset_id = %s AND owner_id = %s",
        (dataset_id, owner_id))
    r = cur.fetchone()
    if not r:
        return None
    return {"source": r[0], "plan": _list(r[1]), "dropped": [str(c) for c in _list(r[2])], "k_target": r[3],
            "k_achieved": r[4], "rows_in": r[5], "rows_suppressed": r[6], "classes": r[7],
            "p29_before": None if r[8] is None else float(r[8]), "p29_after": None if r[9] is None else float(r[9]),
            "at": r[10]}


def latest_protections(cur, owner_id, source_ids) -> dict:
    """``{source dataset id: id of its latest protected copy}`` for the owner."""
    ids = [int(i) for i in source_ids]
    if not ids:
        return {}
    cur.execute("SELECT source_dataset_id, max(protected_dataset_id) FROM _fd.gdpr_protections "
                "WHERE owner_id = %s AND source_dataset_id = ANY(%s) GROUP BY source_dataset_id", (owner_id, ids))
    return {r[0]: r[1] for r in cur.fetchall()}


# ---- the privacy budget (kernel/dp_budget's table), in the caller's transaction ------------------------------------

_LINEAGE = (
    # ``source_dataset_id`` is NULL once the source was deleted: that is no parent, so the copy becomes a root itself
    "WITH RECURSIVE up(id) AS (SELECT %s::bigint UNION SELECT v.source_dataset_id FROM _fd.dataset_versions v "
    "JOIN up ON v.dataset_id = up.id WHERE v.owner_id = %s AND v.source_dataset_id IS NOT NULL), "
    "roots(id) AS (SELECT id FROM up WHERE NOT EXISTS (SELECT 1 FROM _fd.dataset_versions v WHERE v.dataset_id = up.id "
    "AND v.owner_id = %s AND v.source_dataset_id IS NOT NULL)), "
    "down(id) AS (SELECT id FROM roots UNION SELECT v.dataset_id FROM _fd.dataset_versions v JOIN down ON "
    "v.source_dataset_id = down.id WHERE v.owner_id = %s) ")


def lineage_budgets(cur, dataset_id, owner_id) -> list:
    """Every enrolled privacy budget in the dataset's lineage, as ``[{"dataset_id", "total", "spent", "remaining"}]`` by id.

    The lineage is the root of the version chain (walk ``dataset_versions`` up from the dataset; a copy whose source was deleted is
    a root) and all of its descendants: the original, its standardised copy, its protected copies. They hold the same people, so a release from
    any of them is a release about all of them. Empty when nothing in the lineage is enrolled or the budget table is
    missing."""
    cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
    if not cur.fetchone()[0]:
        return []
    try:
        # every id taken, the start id included, must be a dataset of this owner (defence in depth on top of the owner
        # filters of the walk)
        cur.execute(_LINEAGE + "SELECT b.dataset_id, b.total_budget, b.spent FROM _fd.fl_epsilon_budget b "
                    "WHERE b.dataset_id IN (SELECT id FROM down UNION SELECT %s::bigint) AND EXISTS "
                    "(SELECT 1 FROM _fd.metadata_tables m WHERE m.id = b.dataset_id AND m.owner_id = %s) "
                    "ORDER BY b.dataset_id", (dataset_id, owner_id, owner_id, owner_id, dataset_id, owner_id))
    except psycopg2.Error as exc:
        # Fail closed: a budget table that cannot be read (for example a column of another type) is NOT "no budget".
        _log.error("could not read the privacy budgets: %s (pgcode %s)", type(exc).__name__, getattr(exc, "pgcode", None))
        raise GdprProblem(BUDGET_UNREADABLE) from None
    out = []
    for r in cur.fetchall():
        total, spent = float(r[1]), float(r[2])
        out.append({"dataset_id": int(r[0]), "total": total, "spent": spent, "remaining": max(0.0, total - spent)})
    return out


def charge_budgets(cur, dataset_id, owner_id, amount):
    """Take ``amount`` of epsilon from EVERY enrolled budget in the dataset's lineage, or from none.

    Returns the list of dataset ids charged (empty when nothing is enrolled), or None when any one budget cannot take the
    whole amount. Each charge is one atomic statement in the caller's transaction (the kernel helpers commit the
    connection themselves and only look at ``spent >= total``, so a request could overshoot); on None the caller must
    roll back, which undoes the charges already made. The comparison allows ``BUDGET_TOLERANCE`` for floating-point
    rounding of repeated additions. Budgets are taken in id order, so two requests cannot wait for each other.
    """
    amount = float(amount)
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("the epsilon to charge must be a positive finite number")
    budgets = lineage_budgets(cur, dataset_id, owner_id)
    if not budgets:
        return []
    # A refusal must never leave the earlier charges behind, whatever the caller does next.
    cur.execute("SAVEPOINT gdpr_charge")
    charged = []
    for budget in budgets:
        cur.execute("UPDATE _fd.fl_epsilon_budget SET spent = spent + %s, last_updated = NOW() "
                    "WHERE dataset_id = %s AND spent + %s <= total_budget + %s RETURNING spent",
                    (amount, budget["dataset_id"], amount, BUDGET_TOLERANCE))
        if cur.fetchone() is None:
            cur.execute("ROLLBACK TO SAVEPOINT gdpr_charge")
            return None
        charged.append(budget["dataset_id"])
    return charged


def save_noise_run(cur, dataset_id, owner_id, epsilon, columns, charged):
    cur.execute("INSERT INTO _fd.gdpr_noise_runs (dataset_id, owner_id, epsilon, columns_count, charged) "
                "VALUES (%s, %s, %s, %s, %s)", (dataset_id, owner_id, float(epsilon), int(columns), bool(charged)))


# ---- erasure -----------------------------------------------------------------------------------------------------

def assert_erased(cur, dataset_ids, owner_id):
    """Raise EraseIncomplete when any GDPR row of these datasets that belongs to ``owner_id`` is still there (another
    owner's rows are never counted).

    Needs the app role's rights to look; without them (tables missing, or created but not granted yet) nothing can be
    counted and nothing needs to be: the rows go with their dataset through ``ON DELETE CASCADE``.
    """
    ids = [int(i) for i in dataset_ids]
    if not ids or not _own_tables_ready(cur):
        return
    for name, column in (("_fd.gdpr_assessments", "dataset_id"), ("_fd.gdpr_protections", "protected_dataset_id"),
                         ("_fd.gdpr_noise_runs", "dataset_id")):
        cur.execute(f"SELECT count(*) FROM {name} WHERE {column} = ANY(%s) AND owner_id = %s", (ids, owner_id))
        if cur.fetchone()[0]:
            raise EraseIncomplete(f"GDPR rows remain in {name}")


def _own_tables_ready(cur) -> bool:
    return all(_has_rights(cur, name, ("SELECT", "INSERT", "UPDATE", "DELETE")) for name in TABLES)


def purge_owner_rows(cur, owner_id):
    """Guest purge, before the datasets are dropped: delete the owner's GDPR rows explicitly (only with every right;
    otherwise the cascade of the dataset drop does it) and the owner's GDPR audit rows."""
    purge_owner_audit(cur, owner_id)
    if not _own_tables_ready(cur):
        return
    for name in reversed(TABLES):
        cur.execute(f"DELETE FROM {name} WHERE owner_id = %s", (owner_id,))


def purge_owner_audit(cur, owner_id):
    """Delete the guest's own counts-only audit rows of GDPR actions (``resource LIKE 'gdpr_%'``). Needs SELECT (for the
    WHERE) and DELETE on the audit table; without both, nothing can be deleted and nothing is attempted."""
    if _has_rights(cur, AUDIT_TABLE, ("SELECT", "DELETE")):
        cur.execute("DELETE FROM _fd.plugin_audit WHERE actor = %s AND resource LIKE 'gdpr\\_%%'", (owner_id,))


def assert_owner_clear(cur, owner_id):
    """Guest purge, after the datasets were dropped: raise EraseIncomplete when a GDPR row of the owner remains."""
    if _has_rights(cur, AUDIT_TABLE, ("SELECT",)):
        cur.execute("SELECT count(*) FROM _fd.plugin_audit WHERE actor = %s AND resource LIKE 'gdpr\\_%%'", (owner_id,))
        if cur.fetchone()[0]:
            raise EraseIncomplete("GDPR audit rows remain")
    if not _own_tables_ready(cur):
        return
    for name in TABLES:
        cur.execute(f"SELECT count(*) FROM {name} WHERE owner_id = %s", (owner_id,))
        if cur.fetchone()[0]:
            raise EraseIncomplete(f"GDPR rows remain in {name}")
