"""The GDPR pages: who could still be recognised, protect them, add noise (design section 9).

Mounted at ``/gdpr``. Open to admin, curator and tester, and only for a dataset the caller owns (an admin included): the
pages read stored values. Another user's dataset is a 404. Every POST carries the CSRF token. A missing table or missing
rights gives a plain 503 page; any other failure rolls back, is logged as the exception class only, and shows a fixed
sentence. No data value goes into a flash, an event, an audit row or a log: pages show aggregates (counts, class sizes,
means of the owner's own columns) to their owner. Every privacy action is written to ``kernel.audit`` (counts, parameters
and ids), and events are emitted only after the commit.
"""
from __future__ import annotations

import logging

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from kernel import audit, trace
from src.auth.decorators import login_required
from src.auth.guest import register_post_purge_hook, register_purge_hook
from src.dashboard.helpers import assert_can_modify_dataset
from src.fair.logs import log_failure
from src.standardise import concepts as concept_dictionary, store as std_store

from . import dp, generalise, gdpr_store as store, risk as risk_module
from .identifiers import detect_identifier_columns

ROLES = ("admin", "curator", "tester")
UNAVAILABLE = "GDPR protection is not set up on this database yet; ask an admin."
TRY_AGAIN = "Something went wrong. Please try again; if it keeps happening, ask an admin."
K_CHOICES = (2, 3, 5, 10, 20)
SUPPRESS_CHOICES = (0, 5, 10, 20, 35)       # percent of the rows that may be removed
DEFAULT_K = 5
DEFAULT_SUPPRESS = 10

_log = logging.getLogger(__name__)
routes = Blueprint("gdpr_routes", __name__)
register_purge_hook(lambda cur, user_id: store.purge_owner_rows(cur, user_id))
register_post_purge_hook(lambda cur, user_id: store.assert_owner_clear(cur, user_id))


def _page(template, status=200, **context):
    return render_template(template, user_email=session.get("email", ""), **context), status


def _rollback():
    try:
        g.db.rollback()
    except Exception:  # noqa: BLE001
        _log.warning("rollback failed", exc_info=True)


def _emit(event, plain, technical):
    trace.emit(event, plain=plain, technical=technical, pillar="gdpr")


def _guard(dataset_id, fn, as_json=False):
    """Run ``fn(cur, source)`` for a dataset the caller owns, with fixed plain messages instead of a 500.

    ``as_json``: the answer to a script (the preview) is a small JSON error instead of a flash and a redirect."""
    def failed(message, status):
        if as_json:
            return jsonify({"error": message}), status
        flash(message, "warning")
        return redirect(url_for("gdpr_routes.index"))
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                if as_json:
                    return jsonify({"error": UNAVAILABLE}), 503
                return _page("gdpr/unavailable.html", 503, message=UNAVAILABLE)
            source = store.own_dataset(cur, dataset_id, g.user)
            if source is None:
                abort(404)
            assert_can_modify_dataset(cur, dataset_id, g.user, g.role)
            return fn(cur, source)
    except HTTPException:
        raise
    except PermissionError:
        abort(403)
    except store.GdprProblem as exc:
        _rollback()
        return failed(str(exc), 400)
    except Exception as exc:  # noqa: BLE001 — a fixed message; the log gets the exception class only
        _rollback()
        log_failure(_log, "gdpr page", exc)
        return failed(TRY_AGAIN, 500)


# ---- helpers shared by the steps -------------------------------------------------------------------------------

def classify(header, rows):
    """``{"direct": [...], "quasi": [...], "special": [...], "other": [...]}`` of the non-key columns (names only)."""
    hits = {h.column: h.kind for h in detect_identifier_columns(header, rows[:200])}
    out = {"direct": [], "quasi": [], "special": [], "other": []}
    for c in header:
        out[hits.get(c, "other")].append(c)
    return out


def _int_choice(value, choices, default):
    try:
        v = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return v if v in choices else default


def _selection(form, header, classes, patient_col):
    """(quasi-identifiers, sensitive columns, k, errors) from submitted fields; fixed sentences only."""
    errors = []
    qi = [c for c in form.getlist("qi") if c in header and c != patient_col]
    qi = list(dict.fromkeys(qi))
    if any(c in classes["direct"] for c in qi):
        errors.append("A column that identifies people on its own (such as a name) is removed from the protected copy; "
                      "choose quasi-identifiers such as dates and places.")
        qi = [c for c in qi if c not in classes["direct"]]
    if not qi:
        errors.append("Choose at least one quasi-identifier.")
    if len(qi) > generalise.MAX_COLUMNS:
        errors.append(f"Choose at most {generalise.MAX_COLUMNS} quasi-identifiers.")
        qi = qi[:generalise.MAX_COLUMNS]
    sensitive = [c for c in form.getlist("sensitive") if c in header and c not in qi and c != patient_col]
    k = _int_choice(form.get("k"), K_CHOICES, DEFAULT_K)
    return qi, list(dict.fromkeys(sensitive)), k, errors


def _defaults(header, classes, last):
    qi = [c for c in (last["qi"] if last else classes["quasi"]) if c in header][:generalise.MAX_COLUMNS]
    sensitive = [c for c in (last["sensitive"] if last else (classes["special"] + classes["other"])[:1])
                 if c in header and c not in qi]
    return qi, sensitive, (last["k_target"] if last and last["k_target"] in K_CHOICES else DEFAULT_K)


def _risk_from(a):
    return risk_module.Risk(rows=a["rows"], classes=a["classes"], k=a["k"], unique=a["unique"], at_risk=a["at_risk"],
                            k_target=a["k_target"], histogram=a["histogram"])


# ---- the list ----------------------------------------------------------------------------------------------------

@routes.get("/")
@login_required(*ROLES)
def index():
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                return _page("gdpr/unavailable.html", 503, message=UNAVAILABLE)
            datasets = std_store.list_datasets(cur, g.user)
            protected = store.latest_protections(cur, g.user, [d["id"] for d in datasets])
    except Exception as exc:  # noqa: BLE001
        _rollback()
        log_failure(_log, "listing datasets for GDPR", exc)
        return _page("gdpr/unavailable.html", 503, message=TRY_AGAIN)
    return _page("gdpr/index.html", datasets=datasets, protected=protected)


# ---- 1. who could still be recognised --------------------------------------------------------------------------

def _risk_page(cur, source, status=200, errors=(), form_state=None):
    patient_col, header, _, rows = store.read(cur, source, g.user)
    classes = classify(header, rows)
    last = store.last_assessment(cur, source["id"], g.user)
    qi, sensitive, k = form_state or _defaults(header, classes, last)
    link = std_store.version_row(cur, source["id"])
    return _page("gdpr/risk.html", status, source=source, header=header, classes=classes, qi=qi, sensitive=sensitive,
                 k=k, k_choices=K_CHOICES, last=last, errors=list(errors), is_copy=bool(link), protected_copy=bool(link and link[1] == "protected"),
                 max_qi=generalise.MAX_COLUMNS,
                 diagram=None if not last else risk_module.people_view(_risk_from(last)))


def _risk(cur, source):
    if request.method == "GET":
        return _risk_page(cur, source)
    patient_col, header, _, rows = store.read(cur, source, g.user)
    classes = classify(header, rows)
    qi, sensitive, k, errors = _selection(request.form, header, classes, patient_col)
    if errors:
        return _risk_page(cur, source, 400, errors, (qi, sensitive, k))
    pos = {c: i for i, c in enumerate(header)}
    result = risk_module.assess(rows, [pos[c] for c in qi], k)
    p29 = risk_module.p29(header, rows, qi, sensitive)
    store.save_assessment(cur, source["id"], g.user, result, qi, sensitive, p29)
    audit.record("gdpr_risk", actor=g.user, action="create",
                 after={"dataset_id": source["id"], "rows": result.rows, "classes": result.classes, "k": result.k,
                        "unique": result.unique, "at_risk": result.at_risk, "k_target": k,
                        "quasi_columns": len(qi), "p29_computed": p29 is not None})
    g.db.commit()
    _emit("gdpr.risk_assessed",
          f"You measured who could be recognised: {result.at_risk} of {result.rows} rows share their combination "
          f"with fewer than {k} others (smallest group {result.k}).",
          {"dataset_id": source["id"], "k": int(result.k), "p29": float(p29) if p29 is not None else 0.0,
           "at_risk": int(result.at_risk)})
    flash("The risk is measured. Filled dots are people whose combination is shared by fewer than "
          f"{k} rows.", "info")
    return redirect(url_for("gdpr_routes.risk", dataset_id=source["id"]))


@routes.route("/<int:dataset_id>/risk", methods=["GET", "POST"])
@login_required(*ROLES)
def risk(dataset_id):
    return _guard(dataset_id, _risk)
