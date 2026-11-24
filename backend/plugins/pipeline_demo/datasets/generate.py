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
import tempfile
import threading
import time
from pathlib import Path

from . import pfas
from .model import GeneratedDataset, Site, SiteRef

__all__ = [
    "DATASETS_DIR", "GENERATORS", "SITE_REFS", "GeneratedDataset", "Site", "SiteRef", "generate",
    "csv_bytes", "site_slug", "site_files", "materialise", "ensure_materialised", "resolve_example", "MaterialiseError",
]

DATASETS_DIR = Path(__file__).resolve().parent / "files"

# key -> callable returning a GeneratedDataset; each generator task adds its line here.
GENERATORS: dict = {"pfas_consortium": pfas.build}
# key -> tuple of SiteRef in site order; same keys as GENERATORS (a test checks both).
SITE_REFS: dict = {"pfas_consortium": pfas.SITE_REFS}

_verified: set = set()
_lock = threading.RLock()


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


class MaterialiseError(ValueError):
    """The demo files could not be written; the message says what to check."""


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _clean_stale_temps(folder: Path) -> None:
    """Remove temp files left by a crashed run; young ones may belong to a running writer."""
    cutoff = time.time() - 60
    for old in folder.glob("*.tmp"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass


def materialise(key=None, root=None) -> list:
    """Write every site of ``key`` (all datasets when None); skip files whose bytes match.

    Returns the paths in site order. Safe to run concurrently: each file is replaced atomically
    through its own temporary file. The generated data is dropped as soon as its files are written.
    Raises MaterialiseError when a file cannot be written.
    """
    with _lock:
        return _materialise(key, root)


def _materialise(key, root) -> list:
    paths = []
    for k in ([key] if key else list(GENERATORS)):
        refs = SITE_REFS[k]
        slugs = [site_slug(r) for r in refs]
        if len(set(slugs)) != len(slugs):
            raise MaterialiseError(f"{k}: two sites would get the same file name ({slugs})")
        data = generate(k)
        folder = _root(root) / k
        try:
            folder.mkdir(parents=True, exist_ok=True)
            _clean_stale_temps(folder)
            for site, (_, path) in zip(data.sites, site_files(k, root), strict=True):
                content = csv_bytes(site)
                if not (path.is_file() and path.read_bytes() == content):
                    _write_atomic(path, content)
                paths.append(path)
        except OSError as exc:
            raise MaterialiseError(
                f"Cannot write the demo dataset files to {folder} ({exc.strerror or exc}). "
                "Check that the folder exists and the server has write permission."
            ) from exc
        del data
    return paths


def ensure_materialised(key, root=None) -> list:
    """``materialise`` on first use and whenever an expected file is missing; otherwise only list paths."""
    token = (key, str(_root(root)))
    paths = [p for _, p in site_files(key, root)]
    with _lock:
        if token not in _verified or not all(p.is_file() for p in paths):
            materialise(key, root)
            _verified.add(token)
    return paths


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
