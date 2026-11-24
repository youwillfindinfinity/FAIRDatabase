"""Generators, CSV bytes and the files on disk (design section 7.1, updated: generated at setup
into a git-ignored folder at a fixed path; never committed).

``DATASETS_DIR/<dataset_key>/<site_slug>.csv`` holds each site's ``csv_bytes``. ``materialise``
writes them (atomically, skipping files that already match); ``ensure_materialised`` does it
once per process, lazily, on the first demo request that needs a dataset. ``SITE_REFS`` is a
static table of site names and roles per dataset, so listing files never generates data, and
generated data is not kept in memory after it is written.
"""
from __future__ import annotations

import csv
import io
import os
import re
from pathlib import Path

from . import pfas
from .model import GeneratedDataset, Site, SiteRef

__all__ = [
    "DATASETS_DIR", "GENERATORS", "SITE_REFS", "GeneratedDataset", "Site", "SiteRef", "generate",
    "csv_bytes", "site_slug", "site_files", "materialise", "ensure_materialised", "resolve_example",
]

DATASETS_DIR = Path(__file__).resolve().parent / "files"

# key -> callable returning a GeneratedDataset; each generator task adds its line here.
GENERATORS: dict = {"pfas_consortium": pfas.build}
# key -> tuple of SiteRef in site order; same keys as GENERATORS (a test checks both).
SITE_REFS: dict = {"pfas_consortium": pfas.SITE_REFS}

_verified: set = set()


def generate(key: str) -> GeneratedDataset:
    """Build the dataset (deterministic). Not cached: callers keep or drop it themselves."""
    return GENERATORS[key]()


def site_slug(site) -> str:
    return re.sub(r"[^a-z0-9]+", "_", site.name.lower()).strip("_") or "site"


def csv_bytes(site: Site) -> bytes:
    """Deterministic: header row, ``\\n`` line endings, UTF-8, values exactly as generated."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([site.patient_col, *site.columns])
    writer.writerows(site.rows)
    return buf.getvalue().encode("utf-8")


def _root(root):
    return Path(DATASETS_DIR if root is None else root)


def site_files(key, root=None):
    """``[(SiteRef, Path)]`` for a dataset, in site order; the files may not exist yet. No data is generated."""
    base = _root(root) / key
    return [(ref, base / f"{site_slug(ref)}.csv") for ref in SITE_REFS[key]]


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def materialise(key=None, root=None) -> list:
    """Write every site of ``key`` (all datasets when None); skip files whose bytes match.

    Returns the paths in site order. Safe to run concurrently: each file is replaced atomically.
    The generated data is dropped as soon as its files are written.
    """
    paths = []
    for k in ([key] if key else list(GENERATORS)):
        data = generate(k)
        for site, (_, path) in zip(data.sites, site_files(k, root)):
            content = csv_bytes(site)
            if not (path.is_file() and path.read_bytes() == content):
                _write_atomic(path, content)
            paths.append(path)
        del data
    return paths


def ensure_materialised(key, root=None) -> list:
    """``materialise`` once per process and (key, root); later calls only list the paths."""
    token = (key, str(_root(root)))
    if token not in _verified:
        materialise(key, root)
        _verified.add(token)
    return [p for _, p in site_files(key, root)]


def resolve_example(relative, root=None) -> Path:
    """The file for ``relative`` (``<key>/<slug>.csv``), only if it lies inside the folder.

    Raises ValueError otherwise (also for names the file system rejects, such as a very long
    one), so a path from a form can never reach outside the folder.
    """
    if not relative or not isinstance(relative, str) or relative.startswith(("/", "\\")):
        raise ValueError("not an example file")
    try:
        base = _root(root).resolve()
        path = (base / relative).resolve()
        ok = base in path.parents and path.suffix == ".csv" and path.is_file()
    except (OSError, ValueError) as exc:
        raise ValueError("not an example file") from exc
    if not ok:
        raise ValueError("not an example file")
    return path
