"""Reading the sites of a federated run: each dataset the user owns, in its standardised or (where there is one) protected
version, with the data dictionary the standardisation wrote. Owner-scoped like every store; plain SQL strings.

A dataset that was never standardised has no data dictionary: its columns cannot be matched across sites, so models cannot be
averaged. That is not an error to hide: ``NotStandardised`` carries the tip (``contract.STANDARDISE_TIP``) and the id of the
dataset to standardise, and the page links to the standardise page.
"""
from __future__ import annotations

from src.standardise import store as std_store

from . import contract as fc

__all__ = ["MAX_ROWS", "MAX_SITES", "SiteProblem", "NotStandardised", "locate", "resolve", "prepare", "build_from_sites",
           "target_choices", "target_concepts", "partition", "lineages", "HOLDOUT", "SPLIT_SEED"]

MAX_ROWS = 50_000
MAX_SITES = 10
_profile = fc.site_profile
build_from_sites = fc.build_from_sites
HOLDOUT, SPLIT_SEED = fc.HOLDOUT, fc.SPLIT_SEED


class SiteProblem(ValueError):
    """A dataset cannot take part; the message is a fixed plain sentence (never a value)."""


class NotStandardised(SiteProblem):
    """The dataset has no data dictionary. ``dataset_id`` is the one to standardise."""

    def __init__(self, dataset_id):
        super().__init__(fc.STANDARDISE_TIP)
        self.dataset_id = dataset_id


def _regclass(cur, name):
    cur.execute("SELECT to_regclass(%s)", (name,))
    row = cur.fetchone()
    return bool(row and row[0])


def _latest_protected(cur, std_id, owner_id):
    if not _regclass(cur, "_fd.gdpr_protections"):
        return None
    cur.execute("SELECT max(protected_dataset_id) FROM _fd.gdpr_protections WHERE source_dataset_id = %s AND owner_id = %s",
                (std_id, owner_id))
    row = cur.fetchone()
    return row[0] if row and row[0] is not None else None


def locate(cur, dataset_id, owner_id):
    """``{"dataset_id", "std_id", "kind", "label", "dictionary"}``: which table a site is read from and its data dictionary, without
    reading any row (``dataset_id`` may be the original, its standardised copy or a protected copy; the table is the latest
    protected copy of the standardised version when there is one, else the standardised version: ``kind`` says which)."""
    if not std_store.tables_ready(cur):
        raise SiteProblem("Standardisation is not set up on this database yet; ask an admin.")
    first = std_store.own_dataset(cur, dataset_id, owner_id)
    if first is None:
        raise SiteProblem("A chosen dataset was not found.")
    link = std_store.version_row(cur, first["id"])
    if link is None:                                         # an original: use its latest standardised copy, if any
        std_id = std_store.latest_version(cur, first["id"])
        if std_id is None:
            raise NotStandardised(first["id"])
    elif link[1] == "protected":
        std_id = link[0]
        if std_id is None:                                   # the standardised source was deleted
            raise SiteProblem("The standardised version this protected copy was made from no longer exists.")
    else:
        std_id = first["id"]
    report = std_store.load_report(cur, std_id, owner_id)
    if report is None:
        raise NotStandardised(first["id"])
    use_id, kind = std_id, "standardised"
    protected = first["id"] if (link and link[1] == "protected") else _latest_protected(cur, std_id, owner_id)
    if protected is not None:
        use_id, kind = protected, "protected"
    source = std_store.own_dataset(cur, use_id, owner_id)
    if source is None:
        raise SiteProblem("A chosen dataset was not found.")
    return {"dataset_id": use_id, "std_id": std_id, "kind": kind, "label": source["main_table"], "dictionary": report[2],
            "source": source}


def resolve(cur, dataset_id, owner_id):
    """``locate`` plus the rows: ``{"dataset_id", "std_id", "kind", "label", "header", "rows", "dictionary"}`` for one site."""
    site = locate(cur, dataset_id, owner_id)
    try:
        _, header, _, rows = std_store.read_dataset(cur, site.pop("source"), owner_id, max_rows=MAX_ROWS)
    except std_store.DatasetProblem:
        raise SiteProblem(f"A chosen dataset is too large or too wide (one table, at most {MAX_ROWS:,} rows).") from None
    return dict(site, header=header, rows=rows)


def target_choices(sites):
    """The concepts every site can offer as a target: numbers and coded categories that are measurements (concept keys only)."""
    common = None
    for s in sites:
        have = {c for c, p in _profile(s)["concepts"].items() if p["type"] in ("number", "code") and p["role"] != "identifier"}
        common = have if common is None else common & have
    return sorted(common or ())


def target_concepts():
    """``[(concept key, display name)]`` of the concepts a model can predict (numbers that are measurements), for a select box."""
    from src.standardise import concepts as concept_dictionary
    return sorted((c.key, c.display) for c in concept_dictionary.concepts().values()
                  if c.value == "number" and c.kind in ("analyte", "measure"))


def prepare(cur, dataset_ids, owner_id, target, labels=None, today=None):
    """Resolve the sites and build the finalised contract. Returns ``(contract, sites)``; each site dict keeps its rows for
    ``contract.encode_site``. Raises SiteProblem / NotStandardised / ContractError with fixed sentences."""
    ids = [int(i) for i in dict.fromkeys(dataset_ids)]
    if not ids:
        raise SiteProblem("Choose at least one dataset.")
    if len(ids) > MAX_SITES:
        raise SiteProblem(f"Choose at most {MAX_SITES} datasets.")
    sites = [resolve(cur, i, owner_id) for i in ids]
    seen = {}
    for i, s in enumerate(sites, 1):
        if s["std_id"] in seen:
            raise SiteProblem(f"Site {seen[s['std_id']]} and site {i} are versions of the same data: choose one dataset per site.")
        seen[s["std_id"]] = i
    return build_from_sites(sites, target, labels, today)


def partition(site, site_column=None, n_sites=None, seed=20261127, min_rows=fc.MIN_ROWS):
    """Split ONE resolved site into simulated sites: by the value of ``site_column`` (a column of the table; every value is a site)
    or, without it, into ``n_sites`` equal parts by a fixed permutation. Returns resolved-site dicts with the rows subset and a
    label (``part 1`` ...: a value of the column is a data value and is never used as a label). Raises SiteProblem."""
    import numpy as np
    rows, header = site["rows"], site["header"]
    if site_column:
        if site_column not in header:
            raise SiteProblem("The column to split by is not in the dataset.")
        j = header.index(site_column)
        groups = {}
        for r in rows:
            groups.setdefault(r[j], []).append(r)
        parts = [g for _, g in sorted(groups.items(), key=lambda kv: str(kv[0]))]
    else:
        n = int(n_sites or 0)
        if n < 2 or n > MAX_SITES:
            raise SiteProblem(f"Choose between 2 and {MAX_SITES} sites.")
        order = np.random.default_rng(seed).permutation(len(rows))
        parts = [[rows[i] for i in order[k::n]] for k in range(n)]
    if len(parts) < 2 or len(parts) > MAX_SITES:
        raise SiteProblem(f"The split must give between 2 and {MAX_SITES} sites.")
    if any(len(g) < min_rows for g in parts):
        raise SiteProblem(f"Every simulated site needs at least {min_rows} patients.")
    return [dict(site, rows=g, label=f"part {i + 1}") for i, g in enumerate(parts)]


def lineages(cur, owner_id):
    """One entry per dataset lineage the owner has: ``{"id", "name", "reads", "ready"}``. ``id`` is the original (``resolve`` finds
    the table: the newest protected copy, else the standardised copy); ``reads`` is what would be read (``protected``,
    ``standardised`` or ``original``); ``ready`` is False for an original that was never standardised. Copies are not listed
    separately."""
    out = []
    for d in std_store.list_datasets(cur, owner_id):
        if d.get("is_version"):
            continue
        std_id = d.get("version_id")
        reads = "original"
        if std_id:
            reads = "protected" if _latest_protected(cur, std_id, owner_id) is not None else "standardised"
        out.append({"id": d["id"], "name": d["main_table"], "reads": reads, "ready": bool(std_id)})
    return out
