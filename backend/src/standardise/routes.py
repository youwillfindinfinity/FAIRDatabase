"""The standardise pages: map columns to standard terms, harmonise units, check values, see the result.

Mounted at ``/standardise``. Open to admin, curator and tester, and only for a dataset the caller owns
(an admin included): the pages read the stored values and write a new dataset. Every POST carries the
CSRF token (``src/csrf.py``). A missing table or a database error gives a plain message, never a 500.
"""
from __future__ import annotations

import dataclasses
import logging

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from kernel import trace
from src.auth.decorators import login_required
from src.dashboard.helpers import assert_can_modify_dataset

from . import concepts as concept_dictionary, headers, ols, pipeline, store
from .pipeline import CUSTOM, Mapping, MappingError
from .units import CONVERTIBLE, split_unit_suffix

ROLES = ("admin", "curator", "tester")
UNAVAILABLE = "Standardisation is not set up on this database yet; ask an admin."
TRY_AGAIN = "Something went wrong while standardising. Please try again; if it keeps happening, ask an admin."

_log = logging.getLogger(__name__)
routes = Blueprint("standardise_routes", __name__)


def _page(template, status=200, **context):
    return render_template(template, user_email=session.get("email", ""),
                           loinc_notice=concept_dictionary.loinc_notice(), **context), status


def _rollback():
    try:
        g.db.rollback()
    except Exception:  # noqa: BLE001
        _log.warning("rollback failed", exc_info=True)


def _emit(event, plain, technical):
    trace.emit(event, plain=plain, technical=technical, pillar="standardisation")


def _guard(dataset_id, fn, allow_version=False):
    """Run ``fn(cur, source)`` for a dataset the caller owns, with plain messages instead of a 500."""
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                return _page("standardise/unavailable.html", 503, message=UNAVAILABLE)
            source = store.own_dataset(cur, dataset_id, g.user)
            if source is None:
                abort(404)
            assert_can_modify_dataset(cur, dataset_id, g.user, g.role)
            if not allow_version and store.version_row(cur, dataset_id):
                flash("This is already a standardised version. Standardise the original instead.", "info")
                return redirect(url_for("standardise_routes.index"))
            return fn(cur, source)
    except HTTPException:
        raise
    except PermissionError:
        abort(403)
    except store.DatasetProblem as exc:
        _rollback()
        flash(str(exc), "warning")
        return redirect(url_for("standardise_routes.index"))
    except Exception:  # noqa: BLE001 — a plain message, the detail goes to the log
        _rollback()
        _log.exception("standardise failed")
        flash(TRY_AGAIN, "warning")
        return redirect(url_for("standardise_routes.index"))


@routes.get("/")
@login_required(*ROLES)
def index():
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                return _page("standardise/unavailable.html", 503, message=UNAVAILABLE)
            datasets = store.list_datasets(cur, g.user)
    except Exception:  # noqa: BLE001
        _rollback()
        _log.exception("listing datasets for standardisation failed")
        return _page("standardise/unavailable.html", 503, message=TRY_AGAIN)
    return _page("standardise/index.html", datasets=datasets)


# ---- 1. map columns to standard terms ------------------------------------------------------------

def _concept_options():
    cs = concept_dictionary.concepts()
    order = {"analyte": 0, "measure": 1, "demographic": 2, "date": 3, "taxon": 4, "identifier": 5, "unit": 6}
    return sorted((c for c in cs.values() if c.kind != "specimen"), key=lambda c: (order[c.kind], c.display))


def _map_rows(header, suggestions, chosen, custom):
    cs = concept_dictionary.concepts()
    rows, first_search_given = [], False
    for column in header:
        sug = suggestions.get(column)
        key = chosen.get(column, "")
        can_search = not key or key not in cs or cs[key].kind not in ("identifier", "unit")
        rows.append({
            "column": column, "suggestion": sug, "chosen": key, "custom": custom.get(column, ("", "")),
            "can_search": can_search, "first_search": can_search and not first_search_given,
        })
        first_search_given = first_search_given or can_search
    return rows


def _unit_for(column, key, previous):
    c = concept_dictionary.get(key)
    if key == CUSTOM or c is None or c.unit not in CONVERTIBLE:
        return None
    if previous is not None and previous.concept == key and previous.unit:
        return previous.unit
    return split_unit_suffix(headers.header_key(column))[1]


def _map(cur, source):
    patient_col, header = store.read_header(cur, source, g.user)
    saved = {m.column: m for m in store.load_mappings(cur, source["id"])}
    suggestions = headers.suggest_columns(header)
    chosen = {c: (saved[c].concept if c in saved else suggestions[c].concept if c in suggestions else "")
              for c in header}
    custom = {c: (m.code or "", m.label or "") for c, m in saved.items() if m.concept == CUSTOM}
    if request.method == "GET":
        return _page("standardise/map.html", source=source, rows=_map_rows(header, suggestions, chosen, custom),
                     options=_concept_options(), saved=bool(saved))
    mappings, chosen, custom = [], {}, {}
    for column in header:
        key = (request.form.get(f"concept__{column}") or "").strip()
        chosen[column] = key
        if not key:
            continue
        if key == CUSTOM:
            code = (request.form.get(f"custom_code__{column}") or "").strip()
            label = (request.form.get(f"custom_label__{column}") or "").strip()
            custom[column] = (code, label)
            if not (ols.valid_code(code) and ols.valid_label(label)):
                chosen[column] = ""
                flash(f"The searched term for {column} was not valid; search again or pick from the list.", "warning")
                return _page("standardise/map.html", 400, source=source, saved=bool(saved),
                             rows=_map_rows(header, suggestions, chosen, custom), options=_concept_options())
            # a pair the user could have typed or edited is trusted only after an exact OLS4 match
            verified = ols.verify(code, label)
            mappings.append(Mapping(column, CUSTOM, None, code, label, "ols" if verified else "user", bool(verified)))
        else:
            sug = suggestions.get(column)
            mappings.append(Mapping(column, key, _unit_for(column, key, saved.get(column)), None, None,
                                    "dictionary" if sug and sug.concept == key else "user"))
    try:
        pipeline.validate_mappings(header, mappings)
    except MappingError as exc:
        flash(str(exc), "warning")
        return _page("standardise/map.html", 400, source=source, saved=bool(saved),
                     rows=_map_rows(header, suggestions, chosen, custom), options=_concept_options())
    store.save_mappings(cur, source["id"], g.user, mappings)
    g.db.commit()
    unverified = sum(m.concept == CUSTOM and not m.verified for m in mappings)
    if unverified:
        flash(f"{unverified} searched term(s) could not be checked against the ontology and are marked "
              "unverified.", "info")
    _emit("standardise.mapping_saved",
          f"You mapped {len(mappings)} of {len(header)} columns to standard terms.",
          {"dataset_id": source["id"], "mapped_columns": len(mappings),
           "unmapped_columns": len(header) - len(mappings)})
    return redirect(url_for("standardise_routes.index"))


@routes.route("/<int:dataset_id>/map", methods=["GET", "POST"])
@login_required(*ROLES)
def map_columns(dataset_id):
    return _guard(dataset_id, _map)


@routes.get("/search")
@login_required(*ROLES)
def search():
    """Search the ontology service for what the user typed. Online only; offline answers ``online: false``."""
    try:
        return jsonify({"online": True, "hits": ols.search(request.args.get("q", ""))})
    except ols.OlsOffline:
        return jsonify({"online": False, "hits": [], "notice": "The ontology service could not be reached. "
                        "Only the built-in dictionary is available."})
    except ValueError as exc:
        return jsonify({"online": True, "hits": [], "notice": str(exc)}), 400
