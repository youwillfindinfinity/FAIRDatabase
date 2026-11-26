"""The schema.org ``Dataset`` description of a dataset, embedded in its landing page and downloadable.

``USED`` lists every schema.org type and property written here; ``tools/build_sources.py`` verifies each against the
schema.org vocabulary and ``tests`` check that nothing outside ``USED`` is emitted. Built on demand, never stored.
"""
from __future__ import annotations

from . import sources, wanted
from .view import View, non_identifier_entries

__all__ = ["USED", "build", "MAX_VARIABLES"]

USED = wanted.JSONLD_USED
MAX_VARIABLES = 200


def _typed(type_name, **props):
    out = {"@type": type_name}
    out.update({k: v for k, v in props.items() if v not in ("", None, [], ())})
    return out


def build(view: View) -> dict:
    md = view.metadata
    doc = {"@context": "https://schema.org", "@type": "Dataset"}
    if md is None:
        return doc
    lic = sources.licence(md.licence) if md.access == "open" else None
    doc.update({
        "name": md.title or None,
        "description": md.description or None,
        "identifier": view.identifier or None,
        "url": view.landing_url or None,
        "keywords": list(md.subjects) or None,
        "creator": [_typed("Person", name=c.name, sameAs=(f"https://orcid.org/{c.orcid}" if c.orcid else ""),
                           affiliation=(_typed("Organization", name=c.affiliation) if c.affiliation else ""))
                    for c in md.creators] or None,
        "publisher": _typed("Organization", name=md.publisher) if md.publisher else None,
        "datePublished": str(md.publication_year) if md.publication_year else None,
        "license": lic.url if lic else None,
        "isAccessibleForFree": True if md.access == "open" else None,   # on request does not say it costs money
        "conditionsOfAccess": md.access_conditions or None,
        "funder": [_typed("Organization", name=f.funder) for f in md.funding] or None,
        "inLanguage": md.language or None,
        "variableMeasured": [_typed("PropertyValue", name=d.get("label") or d.get("column"),
                                    propertyID=d.get("code") if d.get("verified") is not False else "",
                                    unitText=d.get("unit_ucum") or "")
                             for d in non_identifier_entries(list(view.dictionary))[:MAX_VARIABLES]] or None,
    })
    return {k: v for k, v in doc.items() if v is not None}


def check_vocabulary(doc) -> list:
    """Problems: any property written that the vendored schema.org list does not allow for its type."""
    allowed = sources.schemaorg_pairs()
    problems = []

    def walk(node, type_name):
        if isinstance(node, list):
            for n in node:
                walk(n, type_name)
        elif isinstance(node, dict):
            t = node.get("@type", type_name)
            for key, value in node.items():
                if key in ("@context", "@type"):
                    continue
                if (t, key) not in allowed:
                    problems.append(f"{t}.{key}")
                child_type = {"creator": "Person", "affiliation": "Organization", "publisher": "Organization",
                              "funder": "Organization", "variableMeasured": "PropertyValue"}.get(key)
                if child_type:
                    walk(value, child_type)

    walk(doc, "Dataset")
    return problems
