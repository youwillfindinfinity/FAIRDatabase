"""Helpers shared by the dataset tests."""
import hashlib

from plugins.pipeline_demo.datasets import generate


def digest(sites) -> str:
    """SHA-256 over the CSV bytes of every site, in order."""
    h = hashlib.sha256()
    for s in sites:
        h.update(generate.csv_bytes(s))
    return h.hexdigest()
