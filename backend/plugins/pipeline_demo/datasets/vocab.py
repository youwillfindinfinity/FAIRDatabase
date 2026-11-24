"""Read the vocabulary files. Lines starting with ``#`` are comments."""
from __future__ import annotations

import random
from functools import lru_cache
from pathlib import Path

VOCAB_DIR = Path(__file__).resolve().parent / "vocab"


def _lines(name):
    text = (VOCAB_DIR / name).read_text(encoding="utf-8")
    return [l.rstrip("\n") for l in text.splitlines() if l.strip() and not l.startswith("#")]


@lru_cache(maxsize=None)
def read_lines(name) -> tuple:
    return tuple(l.strip() for l in _lines(name))


@lru_cache(maxsize=None)
def read_table(name) -> tuple:
    """Tab-separated file without a header row: a tuple of tuples of strings."""
    return tuple(tuple(c.strip() for c in l.split("\t")) for l in _lines(name))


def first_names():
    return read_lines("first_names.txt")


def last_names():
    return read_lines("last_names.txt")


def person_name(rng: random.Random) -> str:
    """'First Last' from the fictional lists."""
    return f"{rng.choice(first_names())} {rng.choice(last_names())}"
