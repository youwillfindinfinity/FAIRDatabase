"""Pseudonyms for patient identifiers at upload (design section 9, "Keyed pseudonymisation for new uploads").

With ``FAIRDB_PSEUDONYM_KEY`` set to a secret of at least 32 characters, a patient identifier becomes
HMAC-SHA256(key, identifier) (RFC 2104 with SHA-256, FIPS 198-1): without the key nobody can recompute a pseudonym from
a guessed identifier, which a plain SHA-256 of a short patient number does not prevent. Without a usable key the
platform keeps its earlier behaviour, plain SHA-256, and the admin console says so. The key is its own setting, never
derived from ``SECRET_KEY`` (so rotating that does not break pseudonyms), is read from the environment on every call
and is never logged, printed or stored. Tables written earlier keep the hashes they have.

A table written with one key cannot be linked by hash to a table written with another key (or with none): rotate the
key only when that is acceptable.
"""
from __future__ import annotations

import hashlib
import hmac
import os

__all__ = ["ENV_NAME", "MIN_KEY_CHARS", "key_status", "algorithm", "pseudonymise", "matches", "HMAC", "PLAIN"]

ENV_NAME = "FAIRDB_PSEUDONYM_KEY"
MIN_KEY_CHARS = 32
HMAC, PLAIN = "HMAC-SHA256", "SHA-256"


def _key(environ=None):
    raw = ((environ if environ is not None else os.environ).get(ENV_NAME) or "").strip()
    if len(raw) < MIN_KEY_CHARS or len(set(raw)) < 8:        # a short or repetitive value is not a key
        return None
    return raw.encode("utf-8")


def key_status(environ=None) -> dict:
    """``{"configured": bool, "problem": None | "missing" | "weak"}``: never the key, never a part of it."""
    raw = ((environ if environ is not None else os.environ).get(ENV_NAME) or "").strip()
    if not raw:
        return {"configured": False, "problem": "missing"}
    if _key(environ) is None:
        return {"configured": False, "problem": "weak"}
    return {"configured": True, "problem": None}


def algorithm(environ=None) -> str:
    return HMAC if _key(environ) else PLAIN


def pseudonymise(value, environ=None) -> str:
    """Hex digest of ``value`` (text), keyed when a usable key is configured."""
    data = str(value).encode("utf-8")
    key = _key(environ)
    if key is None:
        return hashlib.sha256(data).hexdigest()
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def matches(value, stored, environ=None):
    """Which algorithm turns ``value`` into ``stored``: ``"HMAC-SHA256"``, ``"SHA-256"`` or None (neither)."""
    stored = str(stored).encode("utf-8")        # bytes: compare_digest raises TypeError on a non-ASCII str
    plain = hashlib.sha256(str(value).encode("utf-8")).hexdigest().encode()
    if hmac.compare_digest(plain, stored):
        return PLAIN
    key = _key(environ)
    if key and hmac.compare_digest(hmac.new(key, str(value).encode("utf-8"), hashlib.sha256).hexdigest().encode(), stored):
        return HMAC
    return None
