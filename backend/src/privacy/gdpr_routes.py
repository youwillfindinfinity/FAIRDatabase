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
from config import limiter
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
NO_ROWS = "This dataset has no rows to protect or release."
TOO_BIG = "This dataset is too large to protect here (at most 20,000 rows)."
NOISE_FAILED = ("The noisy means could not be made from these choices (a chosen column has no numbers, or the columns or "
                "bounds are not usable). Nothing was released and no privacy budget was used.")
BUDGET_REFUSED = ("This release does not fit in the remaining privacy budget of every dataset in this chain; choose a "
                  "smaller epsilon. Nothing was released.")
K_CHOICES = (2, 3, 5, 10, 20)
SUPPRESS_CHOICES = (0, 5, 10, 20, 35)       # percent of the rows that may be removed
DEFAULT_K = 5
DEFAULT_SUPPRESS = 10

_log = logging.getLogger(__name__)
routes = Blueprint("gdpr_routes", __name__)
register_purge_hook(lambda cur, user_id: store.purge_owner_rows(cur, user_id))
register_post_purge_hook(lambda cur, user_id: store.assert_owner_clear(cur, user_id))


def _user_key():
    return "gdpr:" + str(session.get("user") or request.remote_addr)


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
@limiter.limit("30 per minute", key_func=_user_key, methods=["POST"])
def risk(dataset_id):
    return _guard(dataset_id, _risk)


# ---- 2. protect them -----------------------------------------------------------------------------------------

def _protect_inputs(cur, source):
    patient_col, header, patients, rows = store.read(cur, source, g.user)
    classes = classify(header, rows)
    last = store.last_assessment(cur, source["id"], g.user)
    if request.method == "POST":
        qi, sensitive, k, errors = _selection(request.form, header, classes, patient_col)
    else:
        qi, sensitive, k = _defaults(header, classes, last)
        errors = [] if qi else ["Measure the risk first, or choose quasi-identifiers on the risk page."]
    return patient_col, header, patients, rows, classes, qi, sensitive, k, list(errors)


def _plan_columns(header, rows, qi):
    pos = {c: i for i, c in enumerate(header)}
    cols = {c: [r[pos[c]] for r in rows] for c in qi}
    kinds = {c: generalise.guess_kind(c, cols[c]) for c in qi}
    return cols, kinds


def _level_rows(qi, kinds, levels):
    return [dict(column=c, kind=kinds[c], level=levels[c], text=generalise.level_text(kinds[c], levels[c]),
                 steps=[(i, t) for i, t in enumerate(generalise.LEVEL_TEXT[kinds[c]])]) for c in qi]


def _levels_from_form(form, qi, kinds):
    """Levels the user chose, each clamped to its ladder; a missing or bad value means "removed"."""
    out = {}
    for c in qi:
        try:
            v = int(str(form.get(f"level__{c}", "")).strip())
        except ValueError:
            v = generalise.removed_level(kinds[c])
        out[c] = min(max(v, 0), generalise.removed_level(kinds[c]))
    return out


def _after_risk(cols, kinds, levels, k, rows_count):
    out, keep, ev, normal = generalise.apply_levels(cols, kinds, levels, k)
    names = list(out)
    kept_rows = [list(t) for t, kp in zip(zip(*[out[c] for c in names]), keep) if kp] if names else []
    after = risk_module.assess(kept_rows, list(range(len(names))), k) if kept_rows and names else None
    return out, keep, ev, normal, after


def _protect(cur, source):
    link = std_store.version_row(cur, source["id"])
    if link and link[1] == "protected":
        flash("This is already a protected copy. Protect the dataset it was made from instead.", "info")
        return redirect(url_for("gdpr_routes.protected", dataset_id=source["id"]))
    patient_col, header, patients, rows, classes, qi, sensitive, k, errors = _protect_inputs(cur, source)
    action = (request.form.get("action") or "suggest") if request.method == "POST" else "suggest"
    percent = _int_choice(request.form.get("max_suppress"), SUPPRESS_CHOICES, DEFAULT_SUPPRESS)
    state = dict(source=source, header=header, classes=classes, qi=qi, sensitive=sensitive, k=k, k_choices=K_CHOICES,
                 percent=percent, suppress_choices=SUPPRESS_CHOICES, errors=errors, message=None, levels=None,
                 evaluation=None, after=None, keep_all=None, before=None, suggestion=None)
    if not rows:
        raise store.GdprProblem(NO_ROWS)
    if len(rows) > generalise.MAX_ROWS:
        raise store.GdprProblem(TOO_BIG)
    if errors:
        return _page("gdpr/protect.html", 400 if request.method == "POST" else 200, **state, rows_total=len(rows))
    cols, kinds = _plan_columns(header, rows, qi)
    pos = {c: i for i, c in enumerate(header)}
    state["before"] = risk_module.assess(rows, [pos[c] for c in qi], k)
    state["rows_total"] = len(rows)
    if action == "suggest":
        suggestion = generalise.suggest(cols, kinds, k, percent / 100)
        state["suggestion"] = suggestion
        if suggestion is None:
            state["message"] = ("No plan within that suppression limit keeps any rows. Allow more suppression or "
                                "choose fewer quasi-identifiers.")
            state["levels"] = {c: max(generalise.removed_level(kinds[c]) - 1, 0) for c in qi}
        else:
            state["levels"] = suggestion.levels
            state["keep_all"] = suggestion.keep_all
        levels = state["levels"]
    else:
        levels = _levels_from_form(request.form, qi, kinds)
        state["levels"] = levels
    out, keep, ev, normal, after = _after_risk(cols, kinds, levels, k, len(rows))
    kept_view = after or risk_module.Risk(rows=0, classes=0, k=0, unique=0, at_risk=0, k_target=k, histogram=())
    state.update(evaluation=ev, after=after, kinds=kinds, rows_view=_level_rows(qi, kinds, levels),
                 keep_all_rows=_level_rows(qi, kinds, state["keep_all"]) if state["keep_all"] else None,
                 before_view=risk_module.people_view(state["before"]),
                 after_view=risk_module.people_view(kept_view, suppressed=ev.suppressed))
    if action != "create":
        return _page("gdpr/protect.html", 200, **state)
    if ev.kept == 0 or ev.k < k:
        state["errors"] = ["These choices leave no rows in groups of at least "
                           f"{k}. Generalise more or allow more suppression."]
        return _page("gdpr/protect.html", 400, **state)
    direct = set(classes["direct"])
    removed = {c for c in qi if normal[c] >= generalise.removed_level(kinds[c])}
    out_columns = [c for c in header if c not in direct and c not in removed]
    quasi_out = [c for c in qi if c not in removed]
    keep_index = [i for i, kp in enumerate(keep) if kp]
    table = []
    for i in keep_index:
        table.append([out[c][i] if c in out else rows[i][pos[c]] for c in out_columns])
    plan = [dict(column=c, kind=kinds[c], level=int(normal[c]), text=generalise.level_text(kinds[c], normal[c])) for c in qi]
    again = store.existing_protection(cur, source["id"], g.user, plan, k, sensitive)
    if again is not None:                      # a second click, or the same choices again: the copy is already there
        g.db.commit()
        flash("A protected copy with exactly this plan already exists; here it is.", "info")
        return redirect(url_for("gdpr_routes.protected", dataset_id=again))
    sens_out = [c for c in sensitive if c in out_columns]
    last = store.last_assessment(cur, source["id"], g.user)
    if last and last["qi"] == list(qi) and last["sensitive"] == list(sensitive) and last["rows"] == len(rows):
        p29_before = last["p29"]               # the measurement of these very choices: not computed a second time
    else:
        p29_before = risk_module.p29(header, rows, qi, sensitive)
    p29_after = risk_module.p29(out_columns, table, quasi_out, sens_out) if quasi_out else None
    made = store.create_protected(
        cur, owner_id=g.user, source=source, patient_col=patient_col, header=out_columns, rows=table, patients=patients,
        keep=keep, plan=plan, dropped=sorted(direct | removed), k_target=k, k_achieved=int(ev.k), classes=ev.classes,
        p29_before=p29_before, p29_after=p29_after, sensitive=sensitive)
    audit.record("gdpr_protect", actor=g.user, action="create",
                 after={"dataset_id": source["id"], "protected_dataset_id": made.dataset_id, "rows_in": len(rows),
                        "rows_suppressed": ev.suppressed, "k_target": k, "k_achieved": int(ev.k),
                        "levels": [int(normal[c]) for c in qi], "dropped_columns": len(direct | removed)})
    g.db.commit()
    _emit("gdpr.k_anonymity_reached",
          f"You protected the dataset: every combination of quasi-identifiers is now shared by at least {int(ev.k)} rows "
          f"({ev.suppressed} of {len(rows)} rows were removed).",
          {"dataset_id": made.dataset_id, "k": int(ev.k)})
    flash("The protected copy is created. The original and the standardised copy are unchanged.", "info")
    return redirect(url_for("gdpr_routes.protected", dataset_id=made.dataset_id))


def _preview(cur, source):
    """Counts only, for diagram 2: what the chosen levels would leave. POST with the page's CSRF token; changes nothing.

    No row, no value and no column name goes back: numbers and one fixed sentence."""
    link = std_store.version_row(cur, source["id"])
    if link and link[1] == "protected":
        return jsonify({"error": "This is already a protected copy."}), 400
    patient_col, header, _, rows = store.read(cur, source, g.user)
    if not rows:
        return jsonify({"error": NO_ROWS}), 400
    classes = classify(header, rows)
    qi, _, k, errors = _selection(request.form, header, classes, patient_col)
    if errors:
        return jsonify({"error": errors[0]}), 400
    cols, kinds = _plan_columns(header, rows, qi)
    levels = _levels_from_form(request.form, qi, kinds)
    _, keep, ev, _, after = _after_risk(cols, kinds, levels, k, len(rows))
    n = len(rows)
    kept_view = after or risk_module.Risk(rows=0, classes=0, k=0, unique=0, at_risk=0, k_target=k, histogram=())
    view = risk_module.people_view(kept_view, suppressed=int(ev.suppressed))
    view.pop("histogram")
    reaches = bool(ev.kept and ev.k >= k)
    text = (f"With these choices {int(ev.kept)} of {n} rows are kept and {int(ev.suppressed)} "
            f"({round(100 * ev.suppressed / n)}%) are removed. Smallest group afterwards: {int(ev.k)} "
            f"({'reaches' if reaches else 'does not reach'} k = {k}).")
    return jsonify({"people": view, "text": text, "reaches": reaches})


@routes.post("/<int:dataset_id>/preview")
@login_required(*ROLES)
@limiter.limit("120 per minute", key_func=_user_key, methods=["POST"])
def preview(dataset_id):
    return _guard(dataset_id, _preview, as_json=True)


@routes.route("/<int:dataset_id>/protect", methods=["GET", "POST"])
@login_required(*ROLES)
@limiter.limit("30 per minute", key_func=_user_key, methods=["POST"])
def protect(dataset_id):
    return _guard(dataset_id, _protect)


@routes.get("/protected/<int:dataset_id>")
@login_required(*ROLES)
def protected(dataset_id):
    def show(cur, source):
        found = store.protection(cur, source["id"], g.user)
        if found is None:
            abort(404)
        after = risk_module.Risk(rows=found["rows_in"] - found["rows_suppressed"], classes=found["classes"],
                                 k=found["k_achieved"], unique=0, at_risk=0, k_target=found["k_target"],
                                 histogram=())
        return _page("gdpr/protected.html", source=source, found=found, after=after,
                     view=risk_module.people_view(after, suppressed=found["rows_suppressed"]), levels=generalise.LEVEL_TEXT)
    return _guard(dataset_id, show)


# ---- 3. noise ---------------------------------------------------------------------------------------------------

def _numeric_columns(header, rows, classes, patient_col):
    """Columns whose non-empty values are all numbers, that are not identifiers; with the platform's plausible range."""
    pos = {c: i for i, c in enumerate(header)}
    out = []
    for c in header:
        if c == patient_col or c in classes["direct"] or c in classes["quasi"]:
            continue
        values = [r[pos[c]] for r in rows if r[pos[c]] != ""]
        try:
            numbers = [float(v.replace(",", ".")) for v in values]
        except ValueError:
            continue
        if len(numbers) < 2:
            continue
        concept = concept_dictionary.get(c)
        lo = hi = ""
        if concept is not None and isinstance(concept.min, (int, float)) and isinstance(concept.max, (int, float)):
            lo, hi = f"{concept.min:g}", f"{concept.max:g}"
        out.append({"name": c, "n": len(numbers), "lo": lo, "hi": hi})
    return out


def _noise_diagram(n_rows, columns, chosen, bounds, epsilon):
    """Diagram 3's starting numbers: public quantities only (the row count, the public bounds, epsilon)."""
    first = chosen[0] if chosen else (columns[0]["name"] if columns else "")
    lo, hi = bounds.get(first, ("", ""))
    try:
        lo, hi = dp.parse_bounds(lo, hi)
        title = f"Privacy against accuracy for the mean of {first} ({n_rows} rows, bounds {hi - lo:g} wide)"
    except dp.DPError:
        lo = hi = ""
        title = f"Privacy against accuracy for the mean of {first}"
    return dict(title=title, n=n_rows, lo=lo, hi=hi, columns=max(len(chosen), 1), epsilon=epsilon,
                factor=dp.e_to_the(epsilon), table=dp.error_table(n_rows, lo, hi, max(len(chosen), 1)), fixed=False, unit="in the units of the column", form="gd-noise-form")


def _noise(cur, source):
    patient_col, header, _, rows = store.read(cur, source, g.user)
    if not rows:
        raise store.GdprProblem(NO_ROWS)
    n_rows = len(rows)
    classes = classify(header, rows)
    columns = _numeric_columns(header, rows, classes, patient_col)
    budgets = store.lineage_budgets(cur, source["id"], g.user)
    chosen, bounds, errors, results, charged_to = [], {}, [], None, []
    epsilon = 1.0
    action = request.form.get("action") if request.method == "POST" else None
    if request.method == "POST":
        try:
            epsilon = dp.parse_epsilon(request.form.get("epsilon"))
        except dp.DPError as exc:
            errors.append(str(exc))
        names = {c["name"] for c in columns}
        chosen = [c for c in dict.fromkeys(request.form.getlist("col")) if c in names][:dp.MAX_COLUMNS]
        for c in chosen:
            bounds[c] = (request.form.get(f"lo__{c}", ""), request.form.get(f"hi__{c}", ""))
        if not chosen:
            errors.append("Choose at least one column.")
    else:
        chosen = [c["name"] for c in columns[:2]]
        bounds = {c["name"]: (c["lo"], c["hi"]) for c in columns}
    for c in columns:
        c["lo"], c["hi"] = bounds.get(c["name"], (c["lo"], c["hi"]))
    pos = {c: i for i, c in enumerate(header)}
    data = {}
    for c in chosen:
        try:
            lo, hi = dp.parse_bounds(*bounds[c])
        except dp.DPError:
            if request.method == "POST":
                errors.append("Every chosen column needs a lower and an upper bound (numbers, lower below upper).")
                break
            continue
        data[c] = ([float(r[pos[c]].replace(",", ".")) for r in rows if r[pos[c]] != ""], lo, hi)
    diagram = _noise_diagram(n_rows, columns, chosen, bounds, epsilon) if columns else None
    if action == "apply" and not errors and data:
        released = None
        try:
            released = dp.release_means(data, epsilon, n_rows)
        except dp.DPError:                      # after the checks above: its own sentence, not the generic failure
            errors.append(NOISE_FAILED)
        if released is not None:
            charged_to = store.charge_budgets(cur, source["id"], g.user, epsilon) if budgets else []
            if charged_to is None:
                _rollback()                    # undoes the charges already made on the earlier budgets of the chain
                charged_to = []
                audit.record("gdpr_noise", actor=g.user, action="refused",
                             after={"dataset_id": source["id"], "epsilon": epsilon, "columns": len(released),
                                    "n": n_rows, "budgets": len(budgets)})
                g.db.commit()
                errors.append(BUDGET_REFUSED)
            else:
                store.save_noise_run(cur, source["id"], g.user, epsilon, len(released), bool(charged_to))
                audit.record("gdpr_noise", actor=g.user, action="create",
                             after={"dataset_id": source["id"], "epsilon": epsilon, "columns": len(released),
                                    "charged": bool(charged_to), "budgets_charged": len(charged_to), "n": n_rows})
                g.db.commit()
                _emit("gdpr.noise_applied",
                      f"You released noisy means of {len(released)} columns with epsilon {epsilon:g}"
                      f"{' (taken from the privacy budget)' if charged_to else ''}.",
                      {"dataset_id": source["id"], "epsilon": float(epsilon),
                       "epsilon_per_column": float(epsilon / len(released)), "columns": len(released), "n": n_rows})
                results = released
                budgets = store.lineage_budgets(cur, source["id"], g.user)
    status = 400 if errors and request.method == "POST" else 200
    return _page("gdpr/noise.html", status, source=source, columns=columns, chosen=chosen, epsilon=epsilon, errors=errors,
                 results=results, diagram=diagram, budgets=budgets, charged_to=charged_to, eps_min=dp.EPSILON_MIN,
                 eps_max=dp.EPSILON_MAX, max_columns=dp.MAX_COLUMNS)


@routes.route("/<int:dataset_id>/noise", methods=["GET", "POST"])
@login_required(*ROLES)
@limiter.limit("30 per minute", key_func=_user_key, methods=["POST"])
def noise(dataset_id):
    return _guard(dataset_id, _noise)
