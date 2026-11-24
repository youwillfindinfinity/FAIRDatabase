"""Ready-made datasets in a demo session: load from the files on disk, markers, hiding, dropping.

The files are the single source: ``generate.ensure_materialised`` writes them first if they are
missing, then each site is read back with the core reader and created through
``kernel.datasets.create_owned_dataset`` (so the platform data equals the file bytes).
"""
from __future__ import annotations

import functools
import re

from kernel import datasets as kd, privacy

from . import recorder
from .datasets import generate

__all__ = ["LoadError", "load_sites", "load_site_file", "session_datasets", "hidden_provider",
           "demo_main_tables", "drop_user_demo_datasets", "dataset_in_session", "identifier_hits",
           "NotSetUp", "identifiers_already_reviewed"]

_MARKER = "_fd.pipeline_demo_datasets"


class LoadError(ValueError):
    """The demo files could not be prepared or read; the message is plain and safe to show."""


class NotSetUp(LoadError):
    """The marker table is missing (an older database whose boot migration did not apply)."""


NOT_SET_UP = "Demo data loading is not set up on this database yet; ask an admin."


def _marker_exists(cur) -> bool:
    """Checked on every call, never cached: an admin may apply the migration while the app runs."""
    cur.execute("SELECT to_regclass(%s)", (_MARKER,))
    row = cur.fetchone()
    return bool(row and row[0])


def _failed_load_records_nothing(fn):
    """The loader emits ``intake.dataset_loaded`` before the caller commits; if anything fails,
    the rows are rolled back, so the events of this request must not complete a mission."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            recorder.discard_events()
            raise
    return wrapper


def _files(story):
    files = generate.site_files(story.dataset)
    try:
        if not all(p.is_file() for _, p in files):
            generate.materialise(story.dataset)
        generate.ensure_materialised(story.dataset)
    except (generate.MaterialiseError, OSError) as exc:
        raise LoadError(str(exc)) from exc
    return files


def _load_one(cur, session_id, owner_id, story, site, path, role=None):
    try:
        header, rows = kd.read_table(path)
    except (kd.TableError, OSError) as exc:
        raise LoadError(f"The demo file for {site.name} could not be read: {exc}") from exc
    made = kd.create_owned_dataset(
        cur, owner_id=owner_id, name=f"{story.slug} {site.name}", columns=header[1:], rows=rows,
        patient_col=header[0],
        description=f"Synthetic demo data: {site.name} ({story.title}). No real people.",
        origin="Pipeline demo, synthetic data",
    )
    cur.execute(
        f"INSERT INTO {_MARKER} (session_id, dataset_id, table_name, site, role, owner_id) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (session_id, made.dataset_id, made.table_name, site.name, role or site.role, owner_id),
    )
    return made


def _have(cur, session_id):
    cur.execute(f"SELECT site FROM {_MARKER} WHERE session_id = %s", (session_id,))
    return {r[0] for r in cur.fetchall()}


@_failed_load_records_nothing
def load_sites(db, session_id, owner_id, story, roles) -> list:
    """Load the story's sites with a role in ``roles`` that this session has not loaded yet.

    One transaction (committed at the end), serialised per session so a double click cannot
    load twice. Returns ``[(site, CreatedDataset)]`` for what was loaded.
    """
    files = [(s, p) for s, p in _files(story) if s.role in roles]
    done = []
    try:
        with db.cursor() as cur:
            if not _marker_exists(cur):
                raise NotSetUp(NOT_SET_UP)
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"pd_load:{session_id}",))
            have = _have(cur, session_id)
            for site, path in files:
                if site.name not in have:
                    done.append((site, _load_one(cur, session_id, owner_id, story, site, path)))
        db.commit()
    except Exception:
        recorder._safe_rollback(db)      # no half-loaded session
        raise
    return done


@_failed_load_records_nothing
def load_site_file(db, session_id, owner_id, story, site, path) -> bool:
    """Load one site from its example file; False when this session already has it."""
    try:
        with db.cursor() as cur:
            if not _marker_exists(cur):
                raise NotSetUp(NOT_SET_UP)
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"pd_load:{session_id}",))
            if site.name in _have(cur, session_id):
                db.commit()
                return False
            _load_one(cur, session_id, owner_id, story, site, path)
        db.commit()
    except Exception:
        recorder._safe_rollback(db)
        raise
    return True


def session_datasets(db, session_id) -> list:
    """The session's datasets: site, role, main table name, first dataset id and first chunk table."""
    with db.cursor() as cur:
        if not _marker_exists(cur):
            return []
        cur.execute(
            f"SELECT d.site, d.role, d.table_name, d.dataset_id, m.table_name FROM {_MARKER} d "
            "JOIN _fd.metadata_tables m ON m.id = d.dataset_id WHERE d.session_id = %s "
            "ORDER BY d.created_at, d.dataset_id",
            (session_id,),
        )
        return [dict(site=r[0], role=r[1], table_name=r[2], dataset_id=r[3], first_table=r[4])
                for r in cur.fetchall()]


def hidden_provider(cur, user_id):
    """Tables of other users' demo datasets: hidden from ``user_id`` in every core list."""
    cur.execute(
        "SELECT m.table_name FROM _fd.metadata_tables m "
        f"JOIN {_MARKER} d ON d.table_name = m.main_table WHERE d.owner_id <> %s",
        (user_id,),
    )
    return {r[0] for r in cur.fetchall()}


def demo_main_tables(cur, owner_id) -> list:
    cur.execute(f"SELECT DISTINCT table_name FROM {_MARKER} WHERE owner_id = %s", (owner_id,))
    return [r[0] for r in cur.fetchall()]


def drop_user_demo_datasets(cur, owner_id) -> int:
    """Drop the demo datasets of a user (not their other datasets). Call before deleting sessions."""
    if not _marker_exists(cur):
        return 0
    return kd.drop_datasets(cur, owner_id, demo_main_tables(cur, owner_id))


_SAFE = re.compile(r"^[A-Za-z0-9_]+$")
SAMPLE_ROWS = 200


def dataset_in_session(cur, session_id, owner_id, dataset_id):
    """The main table name when this dataset was loaded in this session by this user, else None."""
    cur.execute(
        f"SELECT table_name FROM {_MARKER} WHERE session_id = %s AND dataset_id = %s AND owner_id = %s",
        (session_id, dataset_id, owner_id),
    )
    row = cur.fetchone()
    return row[0] if row else None


def identifier_hits(cur, owner_id, main_table) -> list:
    """Identifier hits (column, kind, reason) of a dataset's chunk tables; values never leave this function."""
    cur.execute(
        "SELECT table_name FROM _fd.metadata_tables WHERE main_table = %s AND owner_id = %s ORDER BY id",
        (main_table, owner_id),
    )
    hits, seen = [], set()
    for (chunk,) in cur.fetchall():
        if not _SAFE.match(chunk):
            raise ValueError(f"unsafe table name {chunk!r}")
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = '_fd' "
            "AND table_name = %s AND column_name <> 'rowid' ORDER BY ordinal_position", (chunk,))
        headers = [r[0] for r in cur.fetchall()]
        if not all(_SAFE.match(h) for h in headers):
            raise ValueError("unsafe column name")
        cols = ", ".join(f'"{h}"' for h in headers)
        cur.execute(f'SELECT {cols} FROM _fd."{chunk}" LIMIT {SAMPLE_ROWS}')
        for hit in privacy.detect_identifier_columns(headers, cur.fetchall()):
            if (hit.column, hit.kind) not in seen:       # wide datasets repeat the key columns per chunk
                seen.add((hit.column, hit.kind))
                hits.append(hit)
    return hits


def identifiers_already_reviewed(cur, session_id, dataset_id) -> bool:
    """True when this session already recorded the review of this dataset."""
    cur.execute(
        "SELECT 1 FROM _fd.pipeline_demo_events WHERE session_id = %s AND event = %s "
        "AND technical->>'dataset_id' = %s LIMIT 1",
        (session_id, "intake.identifiers_reviewed", str(dataset_id)),
    )
    return cur.fetchone() is not None
