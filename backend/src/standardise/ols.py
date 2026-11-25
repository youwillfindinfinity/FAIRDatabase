"""Search the EBI Ontology Lookup Service (OLS4) for a standard term. Optional and online only: with no
connection the caller falls back to the offline dictionary and says so.

Only what the user typed is sent, and only when they press the search button. Nothing is read from
the dataset here.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

__all__ = ["OlsOffline", "search", "verify", "valid_code", "valid_label", "OLS_URL"]

OLS_URL = "https://www.ebi.ac.uk/ols4/api/search"
_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,20}:[A-Za-z0-9_.-]{1,40}$")
TIMEOUT = 4.0


class OlsOffline(RuntimeError):
    """The service could not be reached or answered something unusable."""


def valid_code(code) -> bool:
    return isinstance(code, str) and bool(_CODE.match(code))


def valid_label(label) -> bool:
    return isinstance(label, str) and 1 <= len(label.strip()) <= 200 and "\n" not in label


def search(term, rows=8, opener=urllib.request.urlopen):
    """``[{"code", "label", "ontology"}]`` for ``term``; raises OlsOffline when the service cannot be used."""
    term = (term or "").strip()
    if not 2 <= len(term) <= 80:
        raise ValueError("Type 2 to 80 characters to search.")
    query = urllib.parse.urlencode({"q": term, "type": "class", "rows": rows,
                                    "fieldList": "obo_id,label,ontology_name"})
    hits, seen = [], set()
    try:
        with opener(f"{OLS_URL}?{query}", timeout=TIMEOUT) as response:
            docs = json.load(response)["response"]["docs"]
        for d in docs:
            if not isinstance(d, dict):
                continue
            code, label = d.get("obo_id"), d.get("label")
            if valid_code(code) and valid_label(label) and code not in seen:
                seen.add(code)
                hits.append({"code": code, "label": label.strip(), "ontology": str(d.get("ontology_name", ""))[:20]})
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise OlsOffline("The ontology service could not be reached.") from exc
    return hits


def verify(code, label, opener=urllib.request.urlopen):
    """Does OLS4 know a term with exactly this identifier and this label?

    True for an exact match, False when there is none, None when the service cannot be used (offline).
    A pair typed or edited by the user is only trusted when this says True.
    """
    try:
        hits = search(label, rows=20, opener=opener)
    except OlsOffline:
        return None
    except ValueError:
        return False
    return any(h["code"] == code and h["label"].lower() == label.strip().lower() for h in hits)
