"""Ready-made datasets in a demo session: load from the files on disk, markers, hiding, dropping.

The files are the single source: ``generate.ensure_materialised`` writes them first if they are
missing, then each site is read back with the core reader and created through
``kernel.datasets.create_owned_dataset`` (so the platform data equals the file bytes).
"""
from __future__ import annotations

import functools
import logging
import re

from kernel import datasets as kd, fair as kf, fl as kfl, gdpr as kg, privacy, standardise as ks

from . import recorder
from .datasets import generate
from .story import load_stories

__all__ = ["LoadError", "load_sites", "load_site_file", "session_datasets", "hidden_provider",
           "demo_main_tables", "drop_user_demo_datasets", "dataset_in_session", "identifier_hits",
           "NotSetUp", "identifiers_already_reviewed", "standardised_versions", "unit_conversion_dataset", "DerivedLookupFailed",
           "demo_dataset_ids", "assert_fair_erased", "fair_scores", "pseudonym_example", "pseudonyms_already_viewed",
           "assert_gdpr_erased", "protected_copies", "reusable_datasets", "link_datasets", "main_sites",
           "MAX_SETS", "TOO_MANY", "TOO_MANY_CONTINUE", "continuable", "in_session_lineage", "TooManyCopies", "copies_at_cap", "spends_budget", "budget_spent"]

_log = logging.getLogger(__name__)
_MARKER = "_fd.pipeline_demo_datasets"
_VERSIONS = "_fd.dataset_versions"      # core table of standardisation; may not exist on an older database


class LoadError(ValueError):
    """The demo files could not be prepared or read; the message is plain and safe to show."""


class NotSetUp(LoadError):
    """The marker table is missing (an older database whose boot migration did not apply)."""


NOT_SET_UP = "Demo data loading is not set up on this database yet; ask an admin."


MAX_SETS = 4                             # copies of one site's sample data a user may keep
TOO_MANY = (f"You already have {MAX_SETS} copies of this sample data, so no new one is made. Delete my demo history to "
            "make room (the link on the track menu).")
TOO_MANY_CONTINUE = f"{TOO_MANY} Or choose \"Continue with my data\"."     # only where the card has that button


class TooManyCopies(LoadError):
    """The user has as many copies of the sample data as they may keep."""


def _link_newest(db, cur, session_id, owner_id, story, site) -> None:
    """At the cap a held-back site is not copied again: the user's newest copy of it (with privacy budget left, if any
    has) joins this session."""
    cur.execute(
        f"SELECT d.site, d.role, d.dataset_id, d.table_name FROM {_MARKER} d "
        "JOIN _fd.pipeline_demo_sessions s ON s.id = d.session_id "
        "WHERE d.owner_id = %s AND s.story_slug = ANY(%s) AND d.site = %s ORDER BY d.dataset_id DESC",
        (owner_id, _world_slugs(story), site),
    )
    rows = [dict(site=r[0], role=r[1], dataset_id=r[2], table_name=r[3]) for r in cur.fetchall()]
    pick = next((m for m in rows if not budget_spent(db, owner_id, [m])), rows[0])
    _link(cur, session_id, owner_id, pick)


def _capped(db, cur, session_id, owner_id, story, site) -> bool:
    """Under an owner-keyed lock (held until commit), so two requests cannot both pass the count. At the cap: True when
    an earlier copy was linked instead (a held-back site), else TooManyCopies."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"pd_copies:{owner_id}",))
    if not copies_at_cap(cur, owner_id, story, [site.name]):
        return False
    if site.role != "held_back":
        raise TooManyCopies(TOO_MANY)
    _link_newest(db, cur, session_id, owner_id, story, site.name)
    return True


def _exists(cur, name) -> bool:
    """Checked on every call, never cached: an admin may apply the migration while the app runs."""
    cur.execute("SELECT to_regclass(%s)", (name,))
    row = cur.fetchone()
    return bool(row and row[0])


def _marker_exists(cur) -> bool:
    return _exists(cur, _MARKER)


class DerivedLookupFailed(RuntimeError):
    """The standardised copies exist but could not be looked up; deleting must stop rather than miss them."""


def _derived(cur, sql, params, strict=False) -> list:
    """Rows of a query on the standardised copies, in a savepoint of its own: when it fails (the table
    is missing, a grant is absent) the caller keeps what it already has and only the copies are missed.
    ``strict`` (deleting): when the table exists but the query fails, raise DerivedLookupFailed instead."""
    try:
        if not _exists(cur, _VERSIONS):
            return []
        cur.execute("SAVEPOINT demo_derived")
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.execute("RELEASE SAVEPOINT demo_derived")
        return rows
    except Exception:  # noqa: BLE001
        _log.exception("could not look up the standardised copies of demo data")
        try:
            cur.execute("ROLLBACK TO SAVEPOINT demo_derived")
        except Exception:  # noqa: BLE001
            _log.warning("rollback to savepoint failed", exc_info=True)
        if strict:
            raise DerivedLookupFailed("the standardised copies could not be looked up")
        return []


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
    made = kd.create_owned_dataset(      # a repeated name gets a new random suffix: earlier copies are never touched
        cur, owner_id=owner_id, name=f"{story.world or story.slug} {site.name}", columns=header[1:], rows=rows,
        patient_col=header[0],
        description=f"Synthetic demo data: {site.name} ({story.world_title or story.title}). No real people.",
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
    load twice. Returns ``[(site, CreatedDataset)]`` for what was loaded; None instead of a dataset for an earlier copy
    that was linked because of the cap.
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
                if site.name in have:
                    continue
                if _capped(db, cur, session_id, owner_id, story, site):
                    done.append((site, None))
                else:
                    done.append((site, _load_one(cur, session_id, owner_id, story, site, path)))
        db.commit()
    except Exception:
        recorder._safe_rollback(db)      # no half-loaded session
        raise
    return done


@_failed_load_records_nothing
def load_site_file(db, session_id, owner_id, story, site, path):
    """Load one site from its example file; False when this session already has it, "linked" when an earlier copy was
    linked because of the cap."""
    try:
        with db.cursor() as cur:
            if not _marker_exists(cur):
                raise NotSetUp(NOT_SET_UP)
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"pd_load:{session_id}",))
            if site.name in _have(cur, session_id):
                db.commit()
                return False
            if _capped(db, cur, session_id, owner_id, story, site):
                done = "linked"
            else:
                _load_one(cur, session_id, owner_id, story, site, path)
                done = True
        db.commit()
    except Exception:
        recorder._safe_rollback(db)
        raise
    return done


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


def hidden_provider(cur, user_id, strict=False):
    """Tables of other users' demo datasets: hidden from ``user_id`` in every core list."""
    cur.execute(
        "SELECT m.table_name FROM _fd.metadata_tables m "
        f"JOIN {_MARKER} d ON d.table_name = m.main_table WHERE d.owner_id <> %s",
        (user_id,),
    )
    hidden = {r[0] for r in cur.fetchall()}
    # a standardised copy carries its own demo_hidden flag, so this does not need its source any more
    hidden |= {r[0] for r in _derived(
        cur, "SELECT m.table_name FROM _fd.dataset_versions v JOIN _fd.metadata_tables f ON f.id = v.dataset_id "
        "JOIN _fd.metadata_tables m ON m.main_table = f.main_table "
        "WHERE v.demo_hidden AND v.owner_id <> %s", (user_id,), strict=strict)}
    return hidden


def _hidden_provider_strict(cur, user_id):
    """The same, but a failing copies lookup raises DerivedLookupFailed (used where a miss would leak: search)."""
    return hidden_provider(cur, user_id, strict=True)


hidden_provider.fail_closed = _hidden_provider_strict


def demo_main_tables(cur, owner_id) -> list:
    cur.execute(f"SELECT DISTINCT table_name FROM {_MARKER} WHERE owner_id = %s", (owner_id,))
    tables = [r[0] for r in cur.fetchall()]
    tables += [r[0] for r in _derived(
        cur, "SELECT DISTINCT m.main_table FROM _fd.dataset_versions v JOIN _fd.metadata_tables f ON f.id = v.dataset_id "
        "JOIN _fd.metadata_tables m ON m.main_table = f.main_table "
        "WHERE v.demo_hidden AND v.owner_id = %s", (owner_id,), strict=True)]
    return list(dict.fromkeys(tables))


def standardised_versions(db, session_id) -> dict:
    """``{source dataset id: id of its latest standardised copy}`` for the session's datasets.

    Empty when the standardise tables are missing or the query fails: the board must still load.
    """
    try:
        with db.cursor() as cur:
            if not (_marker_exists(cur) and _exists(cur, _VERSIONS)):
                return {}
            cur.execute(
                "SELECT v.source_dataset_id, max(v.dataset_id) FROM _fd.dataset_versions v "
                f"JOIN {_MARKER} d ON d.dataset_id = v.source_dataset_id "
                "WHERE d.session_id = %s AND v.kind = 'standardised' GROUP BY v.source_dataset_id",
                (session_id,),
            )
            return {r[0]: r[1] for r in cur.fetchall()}
    except Exception:  # noqa: BLE001
        recorder._safe_rollback(db)
        return {}


def unit_conversion_dataset(db, owner_id, dataset_ids):
    """The first of ``dataset_ids`` whose standardisation would convert units, or None.

    The Show me arrow of the unit mission points at it (for the PFAS story that is Harbourview Clinic).
    Never raises: the board must load.
    """
    try:
        with db.cursor() as cur:
            found = ks.rescaling_datasets(cur, owner_id, list(dataset_ids))
        return found[0] if found else None
    except Exception:  # noqa: BLE001
        recorder._safe_rollback(db)
        _log.exception("could not find the dataset that needs a unit conversion")
        return None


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


def demo_dataset_ids(cur, owner_id) -> list:
    """Catalogue ids of the user's demo datasets, copies included: read before deleting, to check the deletion after."""
    if not _marker_exists(cur):
        return []
    tables = demo_main_tables(cur, owner_id)
    if not tables:
        return []
    cur.execute("SELECT id FROM _fd.metadata_tables WHERE owner_id = %s AND main_table = ANY(%s)", (owner_id, tables))
    return [r[0] for r in cur.fetchall()]


def assert_fair_erased(cur, dataset_ids) -> None:
    """Raise ``kernel.fair.EraseIncomplete`` when FAIR rows of the deleted datasets are still there.

    A dataset whose catalogue row is still there was skipped by the drop on purpose (a table shared with another
    owner): its FAIR rows stay with it, so it is not checked. Only the table name is logged."""
    ids = [int(i) for i in dataset_ids]
    if ids:
        cur.execute("SELECT id, main_table FROM _fd.metadata_tables WHERE id = ANY(%s)", (ids,))
        skipped = {r[0]: r[1] for r in cur.fetchall()}
        for name in dict.fromkeys(skipped.values()):
            _log.warning("FAIR rows of table %s were not checked: the drop skipped it", name)
        ids = [i for i in ids if i not in skipped]
    kf.assert_erased(cur, ids)


def fair_scores(db, owner_id, dataset_ids) -> dict:
    """The last recorded FAIR score per dataset; empty when FAIR is not set up or the lookup fails (the board must load)."""
    try:
        with db.cursor() as cur:
            if not _exists(cur, "_fd.fair_scores"):
                return {}
            return kf.latest_scores(cur, owner_id, list(dataset_ids))
    except Exception as exc:  # noqa: BLE001
        recorder._safe_rollback(db)
        _log.error("could not read the FAIR scores for the board: %s (pgcode %s)", type(exc).__name__,
                   getattr(exc, "pgcode", None))
        return {}


def pseudonyms_already_viewed(cur, session_id) -> bool:
    """True when this session already recorded ``intake.pseudonyms_viewed``."""
    cur.execute("SELECT 1 FROM _fd.pipeline_demo_events WHERE session_id = %s AND event = %s LIMIT 1",
                (session_id, "intake.pseudonyms_viewed"))
    return cur.fetchone() is not None


def pseudonym_example(cur, owner_id, story, dataset):
    """One patient identifier before and after: ``(dataset_id, algorithm, before, after)`` or None.

    ``before`` is the first patient number of the site's demo file (a made-up identifier); ``after`` is what the
    platform stored for it, read by the core from the owner's own table (``kernel.privacy.pseudonym_example``: the matching
    stays in the core). The algorithm is only named when recomputing the stored value from ``before`` really gives it; a
    table written under another key gives None, and nothing is shown. The key itself never leaves the core.
    """
    path = next((p for ref, p in generate.site_files(story.dataset) if ref.name == dataset["site"]), None)
    if path is None:
        return None
    try:
        header, rows = kd.read_table(path)
    except (kd.TableError, OSError):
        return None
    if not rows or not header:
        return None
    found = privacy.pseudonym_example(cur, owner_id, dataset["first_table"], header[0], rows[0][0])
    if found is None:
        return None
    return dataset["dataset_id"], found[0], rows[0][0], found[1]


def assert_gdpr_erased(cur, dataset_ids, owner_id) -> None:
    """Raise ``kernel.gdpr.EraseIncomplete`` when GDPR rows of the deleted datasets are still there.

    A dataset whose catalogue row is still there was skipped by the drop on purpose (a table shared with another
    owner): its GDPR rows stay with it, so it is not checked (the same filter as ``assert_fair_erased``). Only the table
    name is logged."""
    ids = [int(i) for i in dataset_ids]
    if ids:
        cur.execute("SELECT id, main_table FROM _fd.metadata_tables WHERE id = ANY(%s)", (ids,))
        skipped = {r[0]: r[1] for r in cur.fetchall()}
        for name in dict.fromkeys(skipped.values()):
            _log.warning("GDPR rows of table %s were not checked: the drop skipped it", name)
        ids = [i for i in ids if i not in skipped]
    kg.assert_erased(cur, ids, owner_id)


def protected_copies(db, owner_id, dataset_ids) -> dict:
    """``{dataset id: id of its latest protected copy}``; empty when GDPR is not set up or the lookup fails (the board must load)."""
    try:
        with db.cursor() as cur:
            if not _exists(cur, "_fd.gdpr_protections"):
                return {}
            return kg.latest_protections(cur, owner_id, list(dataset_ids))
    except Exception:  # noqa: BLE001
        recorder._safe_rollback(db)
        _log.warning("could not read the protected copies for the board")
        return {}


def main_sites(story) -> list:
    """The names of the sites a story starts with."""
    return [ref.name for ref, _ in generate.site_files(story.dataset) if ref.role in ("main", "party")]


def _world_slugs(story) -> list:
    stories = load_stories()
    world = stories.get(story.world)
    return [story.world, *(world.tracks if world else ())]


def reusable_datasets(db, owner_id, story, usable=None) -> dict:
    """The user's datasets of this story's world from earlier sessions that a track can continue with.

    ``{"loaded": rows}`` when every starting site is there as loaded, never standardised, and ``{"standardised": rows}``
    when every one has a standardised copy; per site the newest dataset that qualifies. A missing key: that state is not
    available. ``usable(row)`` narrows what qualifies.
    """
    sites = main_sites(story)
    with db.cursor() as cur:
        if not _marker_exists(cur):
            return {}
        cur.execute(
            f"SELECT d.site, d.role, d.dataset_id, d.table_name FROM {_MARKER} d "
            "JOIN _fd.pipeline_demo_sessions s ON s.id = d.session_id "
            "WHERE d.owner_id = %s AND s.story_slug = ANY(%s) ORDER BY d.dataset_id DESC",
            (owner_id, _world_slugs(story)),
        )
        markers = [dict(site=r[0], role=r[1], dataset_id=r[2], table_name=r[3]) for r in cur.fetchall()]
        copied = {r[0] for r in _derived(
            cur, "SELECT source_dataset_id FROM _fd.dataset_versions WHERE owner_id = %s AND kind = 'standardised'",
            (owner_id,))}
    out = {}
    for state, ok in (("loaded", lambda m: m["dataset_id"] not in copied), ("standardised", lambda m: m["dataset_id"] in copied)):
        found = [next((m for m in markers if m["site"] == site and ok(m) and (usable is None or usable(m))), None)
                 for site in sites]
        if sites and all(found):
            out[state] = found
    return out


def continuable(db, owner_id, story, found=None):
    """``(rows, spent)``: the datasets "Continue with my data" would link to this track, or None; ``spent`` when there are
    earlier datasets but none has the privacy budget for a training run. ``found``: ``reusable_datasets`` if already read."""
    found = reusable_datasets(db, owner_id, story) if found is None else found
    rows = found.get(story.starts_from)
    if not rows or not spends_budget(story) or not budget_spent(db, owner_id, rows):
        return rows, False
    rows = reusable_datasets(db, owner_id, story,     # per site the newest one that still has enough
                             usable=lambda m: not budget_spent(db, owner_id, [m])).get(story.starts_from)
    return rows, rows is None


def in_session_lineage(cur, session_id, owner_id, dataset_id) -> bool:
    """Is this dataset, or the one it was derived from, part of the user's demo session?"""
    start = "SELECT CAST(%s AS bigint)"
    if _exists(cur, _VERSIONS):
        start += (" UNION SELECT v.source_dataset_id FROM _fd.dataset_versions v "
                  "JOIN chain ON v.dataset_id = chain.id")
    cur.execute(
        f"WITH RECURSIVE chain(id) AS ({start}) SELECT 1 FROM {_MARKER} d JOIN chain ON chain.id = d.dataset_id "
        "WHERE d.session_id = %s AND d.owner_id = %s LIMIT 1",
        (dataset_id, session_id, owner_id),
    )
    return cur.fetchone() is not None


def copies_at_cap(cur, owner_id, story, sites) -> bool:
    """Has the user ``MAX_SETS`` datasets of any of these sites of the story's world? A linked dataset counts once."""
    cur.execute(
        f"SELECT d.site, count(DISTINCT d.dataset_id) FROM {_MARKER} d "
        "JOIN _fd.pipeline_demo_sessions s ON s.id = d.session_id "
        "WHERE d.owner_id = %s AND s.story_slug = ANY(%s) GROUP BY d.site",
        (owner_id, _world_slugs(story)),
    )
    counts = dict(cur.fetchall())
    return any(counts.get(site, 0) >= MAX_SETS for site in sites)


def spends_budget(story) -> bool:
    """A track whose missions train models: continuing needs privacy budget left."""
    return story.track is not None and any(act.pillar == "fl" for act in story.acts)


def budget_spent(db, owner_id, rows) -> bool:
    """Has any of these datasets' chains less privacy budget left than one default training run needs? A chain without a
    budget is not spent (it can still be given one). True when it cannot be read: fresh data always works."""
    undone = False
    try:
        with db.cursor() as cur:
            # a savepoint: a caller may hold the copy lock and have loaded sites in this transaction
            cur.execute("SAVEPOINT demo_budget")
            try:
                left = [kfl.remaining(cur, [r["dataset_id"]], owner_id) for r in rows]
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT demo_budget")
                undone = True
                raise
            cur.execute("RELEASE SAVEPOINT demo_budget")
    except Exception:  # noqa: BLE001
        if not undone:                       # the transaction was already broken: nothing in it can be kept
            recorder._safe_rollback(db)
        _log.warning("could not read the privacy budgets of earlier demo data", exc_info=True)
        return True
    return any(x is not None and x + 1e-9 < kfl.DEFAULT_RUN_EPSILON for x in left)


def link_datasets(db, session_id, owner_id, rows) -> None:
    """Mark existing demo datasets of the user as part of this session too. Nothing is copied."""
    with db.cursor() as cur:
        for r in rows:
            _link(cur, session_id, owner_id, r)
    db.commit()


def _link(cur, session_id, owner_id, row) -> None:
    cur.execute(
        f"INSERT INTO {_MARKER} (session_id, dataset_id, table_name, site, role, owner_id) "
        "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (session_id, row["dataset_id"], row["table_name"], row["site"], row["role"], owner_id),
    )
