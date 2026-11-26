"""Database access for FAIR. Plain SQL strings, so a stub cursor can answer them in tests. The caller owns the
transaction. Every function that needs the new tables is only called after ``tables_ready`` said yes.

Every query is keyed by the owner as well as the dataset: nothing here returns another user's row.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import base64

from src.standardise import store as std_store

from .checks import Assessment
from .metadata import Creator, Funding, Metadata, Related
from .logs import log_failure
from .view import View

__all__ = ["TABLES", "IDENTIFIER", "EraseIncomplete", "tables_ready", "load_metadata", "save_metadata",
           "load_identifier", "mint_identifier", "dataset_by_identifier", "record_score", "score_history",
           "latest_scores", "load_view", "assert_erased", "purge_owner_rows", "assert_owner_clear", "new_identifier"]

TABLES = ("_fd.fair_metadata", "_fd.fair_identifiers", "_fd.fair_scores")
IDENTIFIER = re.compile(r"fairdb:[A-Z2-7]{20}")          # always used with fullmatch
MINT_ATTEMPTS = 5
_log = logging.getLogger(__name__)


class EraseIncomplete(RuntimeError):
    """FAIR rows that should be gone are still there; the surrounding deletion must stop and roll back."""


def tables_ready(cur) -> bool:
    """True when all three tables exist and the app role holds SELECT, INSERT, UPDATE and DELETE on each.

    Checked on every call, never cached. Each right is checked on its own and joined with AND (a list of rights
    would mean ANY of them).
    """
    check = " AND ".join(f"has_table_privilege(to_regclass(%s), '{right}')"
                         for right in ("SELECT", "INSERT", "UPDATE", "DELETE"))
    for name in TABLES:
        cur.execute(f"SELECT CASE WHEN to_regclass(%s) IS NULL THEN false ELSE ({check}) END", (name,) * 5)
        row = cur.fetchone()
        if not (row and row[0]):
            return False
    return True


def _lock(cur, dataset_id):
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"fair:{int(dataset_id)}",))


def _list(value):
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, list) else []


def load_metadata(cur, dataset_id, owner_id):
    cur.execute(
        "SELECT title, publisher, publication_year, description, language, creators, subjects, related, funding, "
        "provenance, community_standard, access, licence, access_conditions, access_contact FROM _fd.fair_metadata "
        "WHERE dataset_id = %s AND owner_id = %s",
        (dataset_id, owner_id),
    )
    r = cur.fetchone()
    if not r:
        return None
    try:
        return Metadata(
            title=r[0], publisher=r[1], publication_year=r[2], description=r[3], language=r[4],
            creators=tuple(Creator(c["name"], c.get("orcid", ""), c.get("affiliation", "")) for c in _list(r[5])),
            subjects=tuple(str(s) for s in _list(r[6])),
            related=tuple(Related(x["identifier"], x["identifier_type"], x["relation_type"]) for x in _list(r[7])),
            funding=tuple(Funding(f["funder"], f.get("award", "")) for f in _list(r[8])),
            provenance=r[9], community_standard=r[10], access=r[11], licence=r[12], access_conditions=r[13],
            access_contact=r[14])
    except (KeyError, TypeError, ValueError):
        _log.error("fair metadata of dataset %s could not be read", dataset_id)
        return None


def save_metadata(cur, dataset_id, owner_id, md: Metadata):
    """Insert or replace the dataset's metadata (one row per dataset, serialised per dataset)."""
    _lock(cur, dataset_id)
    cur.execute(
        "INSERT INTO _fd.fair_metadata (dataset_id, owner_id, title, publisher, publication_year, description, language, "
        "creators, subjects, related, funding, provenance, community_standard, access, licence, access_conditions, "
        "access_contact, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, "
        "%s, %s, %s, %s, %s, %s, now()) "
        "ON CONFLICT (dataset_id) DO UPDATE SET title = EXCLUDED.title, publisher = EXCLUDED.publisher, "
        "publication_year = EXCLUDED.publication_year, description = EXCLUDED.description, language = EXCLUDED.language, "
        "creators = EXCLUDED.creators, subjects = EXCLUDED.subjects, related = EXCLUDED.related, "
        "funding = EXCLUDED.funding, provenance = EXCLUDED.provenance, community_standard = EXCLUDED.community_standard, "
        "access = EXCLUDED.access, licence = EXCLUDED.licence, access_conditions = EXCLUDED.access_conditions, "
        "access_contact = EXCLUDED.access_contact, updated_at = now() WHERE _fd.fair_metadata.owner_id = EXCLUDED.owner_id",
        (dataset_id, owner_id, md.title, md.publisher, md.publication_year, md.description, md.language,
         json.dumps([{"name": c.name, "orcid": c.orcid, "affiliation": c.affiliation} for c in md.creators]),
         json.dumps(list(md.subjects)),
         json.dumps([{"identifier": r.identifier, "identifier_type": r.identifier_type, "relation_type": r.relation_type}
                     for r in md.related]),
         json.dumps([{"funder": f.funder, "award": f.award} for f in md.funding]),
         md.provenance, md.community_standard, md.access, md.licence, md.access_conditions, md.access_contact),
    )


def new_identifier() -> str:
    # 13 random bytes are 104 bits: 21 base-32 characters; the first 20 (100 bits) are kept
    return "fairdb:" + base64.b32encode(secrets.token_bytes(13)).decode("ascii").rstrip("=")[:20]


def load_identifier(cur, dataset_id, owner_id) -> str:
    cur.execute("SELECT identifier FROM _fd.fair_identifiers WHERE dataset_id = %s AND owner_id = %s",
                (dataset_id, owner_id))
    row = cur.fetchone()
    return row[0] if row else ""


def mint_identifier(cur, dataset_id, owner_id):
    """(identifier, created): the existing identifier when there is one, else a new random one."""
    _lock(cur, dataset_id)
    existing = load_identifier(cur, dataset_id, owner_id)
    if existing:
        return existing, False
    for _ in range(MINT_ATTEMPTS):
        token = new_identifier()
        cur.execute("INSERT INTO _fd.fair_identifiers (dataset_id, owner_id, identifier) VALUES (%s, %s, %s) "
                    "ON CONFLICT DO NOTHING RETURNING identifier", (dataset_id, owner_id, token))
        if cur.fetchone():
            return token, True
    raise RuntimeError("could not find a free identifier")


def dataset_by_identifier(cur, identifier, owner_id):
    """The dataset id behind ``identifier`` when the caller owns it, else None (another user's looks the same as none)."""
    if not IDENTIFIER.fullmatch(identifier or ""):
        return None
    cur.execute("SELECT dataset_id FROM _fd.fair_identifiers WHERE identifier = %s AND owner_id = %s",
                (identifier, owner_id))
    row = cur.fetchone()
    return row[0] if row else None


def record_score(cur, dataset_id, owner_id, assessment: Assessment):
    cur.execute("INSERT INTO _fd.fair_scores (dataset_id, owner_id, score, details) VALUES (%s, %s, %s, %s::jsonb)",
                (dataset_id, owner_id, assessment.score, json.dumps(assessment.as_json())))


def score_history(cur, dataset_id, owner_id, limit=20) -> list:
    cur.execute("SELECT score, assessed_at FROM _fd.fair_scores WHERE dataset_id = %s AND owner_id = %s "
                "ORDER BY id DESC LIMIT %s", (dataset_id, owner_id, int(limit)))
    return [{"score": r[0], "at": r[1]} for r in cur.fetchall()]


def latest_scores(cur, owner_id, dataset_ids) -> dict:
    ids = [int(i) for i in dataset_ids]
    if not ids:
        return {}
    cur.execute("SELECT DISTINCT ON (dataset_id) dataset_id, score FROM _fd.fair_scores "
                "WHERE owner_id = %s AND dataset_id = ANY(%s) ORDER BY dataset_id, id DESC", (owner_id, ids))
    return {r[0]: r[1] for r in cur.fetchall()}


def _std_facts(cur, dataset_id, owner_id):
    """(dictionary, processing recorded, linked to a copy or an original). Empty when standardisation is unavailable."""
    try:
        cur.execute("SAVEPOINT fair_std")
        facts = ((), False, False)
        if std_store.tables_ready(cur):
            link = std_store.version_row(cur, dataset_id)
            version_id = dataset_id if link else std_store.latest_version(cur, dataset_id)
            if version_id is not None:
                found = std_store.load_report(cur, version_id, owner_id)
                facts = (tuple(found[2]) if found else (), bool(found), True)
        cur.execute("RELEASE SAVEPOINT fair_std")
        return facts
    except Exception as exc:  # noqa: BLE001 — the score then simply earns no standardisation credit
        log_failure(_log, "reading the standardisation facts for the FAIR check", exc)
        try:
            cur.execute("ROLLBACK TO SAVEPOINT fair_std")
        except Exception:  # noqa: BLE001
            _log.warning("rollback to savepoint failed", exc_info=True)
        return (), False, False


def load_view(cur, dataset_id, owner_id, base_url="", configured=False) -> View:
    md = load_metadata(cur, dataset_id, owner_id)
    identifier = load_identifier(cur, dataset_id, owner_id)
    dictionary, processed, linked = _std_facts(cur, dataset_id, owner_id)
    landing = f"{base_url.rstrip('/')}/fair/id/{identifier}" if (base_url and identifier) else ""
    return View(dataset_id=dataset_id, metadata=md, identifier=identifier, landing_url=landing, dictionary=dictionary,
                public_url_configured=bool(configured and base_url), processing_recorded=processed,
                derived_link=linked)


def assert_erased(cur, dataset_ids):
    """Raise EraseIncomplete when any FAIR row of these datasets is still there.

    Needs the app role's rights to look. Without them (tables missing, or created but not granted yet) nothing can be
    counted, and nothing needs to be: the rows go with their dataset through ``ON DELETE CASCADE``.
    """
    ids = [int(i) for i in dataset_ids]
    if not ids or not tables_ready(cur):
        return
    for name in TABLES:
        cur.execute(f"SELECT count(*) FROM {name} WHERE dataset_id = ANY(%s)", (ids,))
        if cur.fetchone()[0]:
            raise EraseIncomplete(f"FAIR rows remain in {name}")


def purge_owner_rows(cur, owner_id):
    """Guest purge, before the datasets are dropped: delete the owner's FAIR rows explicitly, child tables first.

    Only when the app role holds all four rights on all three tables; otherwise it does nothing and the cascade of
    ``drop_owned_datasets`` removes them (a missing right must never block the purge of a guest).
    """
    if not tables_ready(cur):
        return
    for name in reversed(TABLES):
        cur.execute(f"DELETE FROM {name} WHERE owner_id = %s", (owner_id,))


def assert_owner_clear(cur, owner_id):
    """Guest purge, after the datasets were dropped: raise EraseIncomplete when a FAIR row of the owner remains."""
    if not tables_ready(cur):
        return
    for name in TABLES:
        cur.execute(f"SELECT count(*) FROM {name} WHERE owner_id = %s", (owner_id,))
        if cur.fetchone()[0]:
            raise EraseIncomplete(f"FAIR rows remain in {name}")
