"""The standardise pages: map columns to standard terms, harmonise units, check values, see the result.

Mounted at ``/standardise``. Open to admin, curator and tester, and only for a dataset the caller owns
(an admin included): the pages read the stored values and write a new dataset. Every POST carries the
CSRF token (``src/csrf.py``). A missing table or a database error gives a plain message, never a 500.
"""
from __future__ import annotations

import csv
import dataclasses
import io
import logging

from flask import Blueprint, Response, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from kernel import trace
from config import limiter
from src.auth.decorators import login_required
from src.dashboard.helpers import assert_can_modify_dataset

from src.privacy.identifiers import detect_identifier_columns

from . import concepts as concept_dictionary, headers, ols, pipeline, store
from .pipeline import CUSTOM, Mapping, MappingError, UndecidedIssues, UnitNeeded
from .units import CONVERTIBLE, split_unit_suffix
from .values import AMBIGUITY_CHOICES, ISSUE_LABELS

ROLES = ("admin", "curator", "tester")
MAX_VERIFY = 10                  # ontology checks per save; the rest are stored unverified
UNAVAILABLE = "Standardisation is not set up on this database yet; ask an admin."
TRY_AGAIN = "Something went wrong while standardising. Please try again; if it keeps happening, ask an admin."

_log = logging.getLogger(__name__)
routes = Blueprint("standardise_routes", __name__)


def _page(template, status=200, **context):
    return render_template(template, user_email=session.get("email", ""), current_path=request.path,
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
                return redirect(url_for("standardise_routes.result", version_id=dataset_id))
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


def _identifier_like(column) -> bool:
    """Does the column NAME look like an identifier (name, postcode, date of birth...)? Names only, no values."""
    return bool(detect_identifier_columns([column], []))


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
            "prefill": not _identifier_like(column),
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


def _verify_custom_terms():
    """Check the searched terms of a posted mapping against the ontology, BEFORE any database work, so no
    transaction waits on the network. At most MAX_VERIFY are checked; the rest count as unchecked (False).
    Returns ({column: True | False | None}, how many were over the cap)."""
    verdicts, over = {}, 0
    for key, value in request.form.items():
        if not key.startswith("concept__") or value.strip() != CUSTOM:
            continue
        column = key[len("concept__"):]
        code = (request.form.get(f"custom_code__{column}") or "").strip()
        label = (request.form.get(f"custom_label__{column}") or "").strip()
        if not (ols.valid_code(code) and ols.valid_label(label)):
            continue
        if len(verdicts) >= MAX_VERIFY:
            verdicts[column] = False
            over += 1
        else:
            verdicts[column] = ols.verify(code, label)
    return verdicts, over


def _map(cur, source, verdicts=None, over=0):
    verdicts = verdicts or {}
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
            verified = verdicts.get(column)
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
    if over:
        flash(f"Only the first {MAX_VERIFY} searched terms were checked against the ontology; "
              f"{over} more are saved unverified.", "info")
    if unverified - over > 0:
        flash(f"{unverified - over} searched term(s) could not be checked against the ontology and are marked "
              "unverified.", "info")
    _emit("standardise.mapping_saved",
          f"You mapped {len(mappings)} of {len(header)} columns to standard terms.",
          {"dataset_id": source["id"], "mapped_columns": len(mappings),
           "unmapped_columns": len(header) - len(mappings)})
    return redirect(url_for("standardise_routes.units", dataset_id=source["id"]))


@routes.route("/<int:dataset_id>/map", methods=["GET", "POST"])
@login_required(*ROLES)
def map_columns(dataset_id):
    verdicts, over = _verify_custom_terms() if request.method == "POST" else ({}, 0)
    return _guard(dataset_id, lambda cur, source: _map(cur, source, verdicts, over))


def _user_key():
    return "std-search:" + str(session.get("user") or request.remote_addr)


@routes.post("/search")
@login_required(*ROLES)
@limiter.limit("30 per minute", key_func=_user_key)
def search():
    """Search the ontology service for what the user typed. Online only; offline answers ``online: false``.
    A POST with the CSRF token, so the typed words are not written to access logs."""
    try:
        return jsonify({"online": True, "hits": ols.search(request.form.get("q", ""))})
    except ols.OlsOffline:
        return jsonify({"online": False, "hits": [], "notice": "The ontology service could not be reached. "
                        "Only the built-in dictionary is available."})
    except ValueError as exc:
        return jsonify({"online": True, "hits": [], "notice": str(exc)}), 400


# ---- 2. units --------------------------------------------------------------------------------------

def _saved_or_redirect(cur, source, header):
    mappings = store.load_mappings(cur, source["id"])
    if not mappings:
        flash("Map the columns to standard terms first.", "info")
        return None, redirect(url_for("standardise_routes.map_columns", dataset_id=source["id"]))
    try:
        pipeline.validate_mappings(header, mappings)
    except MappingError as exc:
        flash(f"The saved mapping no longer fits this dataset ({exc}). Map the columns again.", "warning")
        return None, redirect(url_for("standardise_routes.map_columns", dataset_id=source["id"]))
    return mappings, None


def _unit_rows(analysis, mappings):
    by_col = {m.column: m for m in mappings}
    rows = []
    for info in analysis.columns:
        if info.target_unit not in CONVERTIBLE or info.action == "removed":
            continue
        rows.append({"info": info, "mapping": by_col[info.column], "chosen": by_col[info.column].unit or "",
                     "from_unit_column": not info.unit_missing and by_col[info.column].unit is None})
    return rows


def _units(cur, source):
    patient_col, header, patients, data = store.read_dataset(cur, source, g.user)
    mappings, back = _saved_or_redirect(cur, source, header)
    if back:
        return back
    if request.method == "POST":
        has_unit_column = any(m.concept != CUSTOM and concept_dictionary.get(m.concept).kind == "unit"
                              for m in mappings)
        units = {}
        for m in mappings:
            c = concept_dictionary.get(m.concept) if m.concept != CUSTOM else None
            if c is None or c.unit not in CONVERTIBLE or has_unit_column:
                continue
            chosen = (request.form.get(f"unit__{m.column}") or "").strip()
            if chosen not in CONVERTIBLE:
                flash("Choose a unit for every concentration column.", "warning")
                analysis = pipeline.analyse(header, data, mappings)
                return _page("standardise/units.html", 400, source=source, units=_unit_rows(analysis, mappings),
                             options=CONVERTIBLE)
            units[m.column] = chosen
        store.save_units(cur, source["id"], g.user, units)
        g.db.commit()
        mappings = [dataclasses.replace(m, unit=units.get(m.column, m.unit)) for m in mappings]
        analysis = pipeline.analyse(header, data, mappings)
        converted = sum(i.converted for i in analysis.columns)
        n_columns = len(_unit_rows(analysis, mappings))
        _emit("standardise.units_harmonised",
              f"You set the units of {n_columns} concentration columns; {converted} values will be converted "
              "to one unit.",
              {"dataset_id": source["id"], "converted_values": converted, "concepts": n_columns})
        return redirect(url_for("standardise_routes.issues", dataset_id=source["id"]))
    analysis = pipeline.analyse(header, data, mappings)
    return _page("standardise/units.html", source=source, units=_unit_rows(analysis, mappings), options=CONVERTIBLE)


@routes.route("/<int:dataset_id>/units", methods=["GET", "POST"])
@login_required(*ROLES)
def units(dataset_id):
    return _guard(dataset_id, _units)


# ---- 3. value issues, then the new dataset ----------------------------------------------------------

def _issues(cur, source):
    if request.method == "POST":
        store.lock_dataset(cur, source["id"])        # before the rows are read
    patient_col, header, patients, data = store.read_dataset(cur, source, g.user)
    mappings, back = _saved_or_redirect(cur, source, header)
    if back:
        return back
    analysis = pipeline.analyse(header, data, mappings)
    missing = [i.column for i in analysis.columns if i.unit_missing]
    if missing:
        flash("Choose a unit for every concentration column first.", "info")
        return redirect(url_for("standardise_routes.units", dataset_id=source["id"]))
    first = {gr.key: (request.form.get(f"d:{gr.key}") or "").strip() for gr in analysis.groups.values()}
    resolved = pipeline.resolve(analysis, first) if request.method == "POST" else analysis
    groups = pipeline.page_groups(analysis, first, resolved) if request.method == "POST" \
        else list(analysis.groups.values())

    def show(status, **extra):
        return _page("standardise/issues.html", status, source=source, groups=groups, labels=ISSUE_LABELS,
                     n_rows=analysis.n_rows, ambiguity=AMBIGUITY_CHOICES, **extra)

    if request.method == "GET":
        return show(200)
    decisions = {gr.key: (request.form.get(f"d:{gr.key}") or "").strip() for gr in groups}
    try:
        outcome = pipeline.apply(analysis, mappings, decisions, patient_column=patient_col)
    except UndecidedIssues:
        flash("Decide what to do with every problem first.", "warning")
        return show(400, decisions=decisions)
    except UnitNeeded:
        flash("Choose a unit for every concentration column first.", "info")
        return redirect(url_for("standardise_routes.units", dataset_id=source["id"]))
    if not outcome.rows:
        flash("Every row would be dropped, so there would be nothing left. Keep or blank some values instead.",
              "warning")
        return show(400, decisions=decisions)
    try:
        made = store.create_version(cur, owner_id=g.user, source=source, patient_col=patient_col,
                                    patients=patients, outcome=outcome)
    except ValueError:              # the loader refused the table; the detail goes to the log
        _rollback()
        _log.exception("the standardised dataset was refused")
        flash("The standardised dataset could not be created from this data. Please check the mapping.", "warning")
        return redirect(url_for("standardise_routes.issues", dataset_id=source["id"]))
    g.db.commit()
    if groups:
        _emit("standardise.value_issues_resolved",
              f"You decided what to do with {len(groups)} kinds of problem values ({outcome.resolved} values).",
              {"dataset_id": source["id"], "issues": len(groups), "resolved": outcome.resolved})
    _emit("standardise.dataset_created",
          f"Created a standardised copy: {len(outcome.rows)} rows and {len(outcome.header)} columns. "
          "The original is unchanged.",
          {"dataset_id": made.dataset_id, "source_dataset_id": source["id"], "rows": len(outcome.rows),
           "columns": len(outcome.header),
           "concepts": sorted(d["concept"] for d in outcome.dictionary if d["concept"] and d["concept"] != CUSTOM)})
    return redirect(url_for("standardise_routes.result", version_id=made.dataset_id))


@routes.route("/<int:dataset_id>/issues", methods=["GET", "POST"])
@login_required(*ROLES)
def issues(dataset_id):
    return _guard(dataset_id, _issues)


# ---- 4. the result ---------------------------------------------------------------------------------

def _result(cur, source):
    found = store.load_report(cur, source["id"], g.user)
    if found is None:
        abort(404)
    source_id, report, dictionary = found
    return _page("standardise/result.html", source=source, source_id=source_id, report=report,
                 dictionary=dictionary, labels=ISSUE_LABELS, credit=_credit(dictionary))


def _credit(dictionary):
    systems = [d.get("system") for d in dictionary] + [(d.get("specimen") or {}).get("system") for d in dictionary]
    return concept_dictionary.credit_line(systems)


def _dictionary_csv(cur, source):
    found = store.load_report(cur, source["id"], g.user)
    if found is None:
        abort(404)
    dictionary = found[2]
    out = io.StringIO()
    for line in (_credit(dictionary), concept_dictionary.loinc_notice()):
        if line:
            out.write(f"# {line}\n")
    fields = ["column", "source_column", "concept", "label", "system", "code", "code_label", "type", "unit_ucum",
              "role", "specimen", "code_set", "verified"]
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(fields)
    for d in dictionary:
        row = []
        for f in fields:
            v = d.get(f)
            if f == "specimen":
                v = (v or {}).get("code")
            elif f == "code_set":
                v = " ".join(v) if v else ""
            row.append("" if v is None else v)
        writer.writerow([_csv_safe(v) for v in row])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="data_dictionary_{source["id"]}.csv"'})


def _csv_safe(value):
    """A cell that starts like a formula is prefixed, so a spreadsheet shows it as text."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else value


@routes.get("/result/<int:version_id>/dictionary.csv")
@login_required(*ROLES)
def result_dictionary(version_id):
    return _guard(version_id, _dictionary_csv, allow_version=True)


@routes.get("/result/<int:version_id>")
@login_required(*ROLES)
def result(version_id):
    return _guard(version_id, _result, allow_version=True)
