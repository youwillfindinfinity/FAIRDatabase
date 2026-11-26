"""The FAIR pages: describe a dataset, run the self-assessment, get a local identifier, read its landing page.

Mounted at ``/fair``. Open to admin, curator and tester, and only for a dataset the caller owns (an admin included):
the pages read and write one user's dataset description. Another user's dataset, or identifier, looks like one that does
not exist (404). Every POST carries the CSRF token (``src/csrf.py``). A missing table or missing rights gives a plain
503 page; any other failure rolls back, is logged, and shows a fixed sentence. Nothing a user typed, no data value and
no exception text goes into a flash, an event or the log. Events are emitted only after the commit.
"""
from __future__ import annotations

import logging

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from kernel import trace
from src.auth.decorators import login_required
from src.auth.guest import register_post_purge_hook, register_purge_hook
from src.dashboard.helpers import assert_can_modify_dataset
from src.standardise import store as std_store

from . import checks, datacite, jsonld, metadata, sources, store
from .logs import log_failure
from .urls import configured_base

ROLES = ("admin", "curator", "tester")
UNAVAILABLE = "FAIR is not set up on this database yet; ask an admin."
TRY_AGAIN = "Something went wrong. Please try again; if it keeps happening, ask an admin."

_log = logging.getLogger(__name__)
routes = Blueprint("fair_routes", __name__)
register_purge_hook(lambda cur, user_id: store.purge_owner_rows(cur, user_id))
register_post_purge_hook(lambda cur, user_id: store.assert_owner_clear(cur, user_id))


def _page(template, status=200, **context):
    return render_template(template, user_email=session.get("email", ""), current_path=request.path, principles=sources.principle_texts(),
                           **context), status


def _rollback():
    try:
        g.db.rollback()
    except Exception:  # noqa: BLE001
        _log.warning("rollback failed", exc_info=True)


def _emit(event, plain, technical):
    trace.emit(event, plain=plain, technical=technical, pillar="fair")


def _base() -> tuple:
    """(address, configured): the platform's public address; ``configured`` is False when it is only this request's."""
    configured = configured_base()
    return (configured, True) if configured else (request.url_root.rstrip("/"), False)


def _guard(dataset_id, fn):
    """Run ``fn(cur, source)`` for a dataset the caller owns, with fixed plain messages instead of a 500."""
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                return _page("fair/unavailable.html", 503, message=UNAVAILABLE)
            source = std_store.own_dataset(cur, dataset_id, g.user)
            if source is None:
                abort(404)
            assert_can_modify_dataset(cur, dataset_id, g.user, g.role)
            return fn(cur, source)
    except HTTPException:
        raise
    except PermissionError:
        abort(403)
    except Exception as exc:  # noqa: BLE001 — a fixed message; the log gets the exception class only
        _rollback()
        log_failure(_log, "fair page", exc)
        flash(TRY_AGAIN, "warning")
        return redirect(url_for("fair_routes.index"))


@routes.get("/")
@login_required(*ROLES)
def index():
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                return _page("fair/unavailable.html", 503, message=UNAVAILABLE)
            datasets = std_store.list_datasets(cur, g.user)
            scores = store.latest_scores(cur, g.user, [d["id"] for d in datasets])
    except Exception as exc:  # noqa: BLE001
        _rollback()
        log_failure(_log, "listing datasets for FAIR", exc)
        return _page("fair/unavailable.html", 503, message=TRY_AGAIN)
    return _page("fair/index.html", datasets=datasets, scores=scores)


# ---- describe ---------------------------------------------------------------------------------------------------

def form_values(md) -> dict:
    """The form's field names and values for ``md`` (blank when nothing is saved yet)."""
    v = {}
    if md is None:
        return v
    v.update(title=md.title, publisher=md.publisher, publication_year=str(md.publication_year or ""),
             description=md.description, language=md.language, subjects="\n".join(md.subjects),
             provenance=md.provenance, community_standard=md.community_standard, access=md.access,
             licence=md.licence, access_conditions=md.access_conditions, access_contact=md.access_contact)
    for i, c in enumerate(md.creators):
        v.update({f"creator_name_{i}": c.name, f"creator_orcid_{i}": c.orcid, f"creator_affiliation_{i}": c.affiliation})
    for i, r in enumerate(md.related):
        v.update({f"related_id_{i}": r.identifier, f"related_type_{i}": r.identifier_type, f"related_rel_{i}": r.relation_type})
    for i, f in enumerate(md.funding):
        v.update({f"funding_funder_{i}": f.funder, f"funding_award_{i}": f.award})
    return v


def _rows(values, prefix, field, minimum, maximum):
    used = [i for i in range(maximum) if values.get(f"{prefix}_{field}_{i}")]
    return range(min(maximum, max(minimum, (max(used) + 2) if used else minimum)))


def _describe_page(source, values, errors, status=200):
    return _page("fair/describe.html", status, source=source, v=values, errors=errors, licences=sources.licences(),
                 id_types=sources.datacite_values("enum:relatedIdentifierType"),
                 relations=sources.datacite_values("enum:relationType"),
                 creator_rows=_rows(values, "creator", "name", 3, metadata.MAX_CREATORS),
                 related_rows=_rows(values, "related", "id", 2, metadata.MAX_RELATED),
                 funding_rows=_rows(values, "funding", "funder", 2, metadata.MAX_FUNDING))


def _describe(cur, source):
    if request.method == "GET":
        return _describe_page(source, form_values(store.load_metadata(cur, source["id"], g.user)), [])
    md, errors = metadata.parse_form(request.form)
    if errors:
        return _describe_page(source, request.form.to_dict(), errors, 400)
    store.save_metadata(cur, source["id"], g.user, md)
    g.db.commit()
    _emit("fair.metadata_saved", f"You saved the description of the dataset: {metadata.filled_fields(md)} fields filled in.",
          {"dataset_id": source["id"], "filled_fields": metadata.filled_fields(md)})
    flash("The description is saved.", "info")
    return redirect(url_for("fair_routes.score", dataset_id=source["id"]))


@routes.route("/<int:dataset_id>/describe", methods=["GET", "POST"])
@login_required(*ROLES)
def describe(dataset_id):
    return _guard(dataset_id, _describe)


# ---- score and identifier ---------------------------------------------------------------------------------------

def _score_page(cur, source, status=200):
    view = store.load_view(cur, source["id"], g.user, *_base())
    return _page("fair/score.html", status, source=source, view=view, assessment=checks.assess(view),
                 history=store.score_history(cur, source["id"], g.user), weights=checks.WEIGHTS)


def _score(cur, source):
    if request.method == "GET":
        return _score_page(cur, source)
    view = store.load_view(cur, source["id"], g.user, *_base())
    assessment = checks.assess(view)               # always computed here: the client sends no score
    store.record_score(cur, source["id"], g.user, assessment)
    g.db.commit()
    _emit("fair.score_computed", "You ran the FAIR self-assessment and recorded the score.",
          {"dataset_id": source["id"], "score": int(assessment.score)})
    flash("The score is recorded. It is a self-assessment, not a certification.", "info")
    return redirect(url_for("fair_routes.score", dataset_id=source["id"]))


@routes.route("/<int:dataset_id>/score", methods=["GET", "POST"])
@login_required(*ROLES)
def score(dataset_id):
    return _guard(dataset_id, _score)


def _mint(cur, source):
    md = store.load_metadata(cur, source["id"], g.user)
    if md is None or not md.access:
        flash("Choose open access with a licence, or access on request, on the describe page first.", "warning")
        return redirect(url_for("fair_routes.describe", dataset_id=source["id"]))
    identifier, created = store.mint_identifier(cur, source["id"], g.user)
    g.db.commit()
    if created:
        _emit("fair.identifier_minted", "You gave the dataset a local identifier.",
              {"dataset_id": source["id"], "identifier": identifier, "licence": md.licence or "on_request"})
        flash("The dataset has a local identifier now. It is not a DOI.", "info")
    else:
        flash("The dataset already has its identifier.", "info")
    return redirect(url_for("fair_routes.score", dataset_id=source["id"]))


@routes.post("/<int:dataset_id>/identifier")
@login_required(*ROLES)
def identifier(dataset_id):
    return _guard(dataset_id, _mint)


# ---- the landing page and the exports ---------------------------------------------------------------------------

def _landing_target(identifier_text, fn):
    """Owner-only lookup by identifier; an unknown, malformed or someone else's identifier is a 404."""
    if not store.IDENTIFIER.fullmatch(identifier_text or ""):
        abort(404)
    try:
        with g.db.cursor() as cur:
            if not store.tables_ready(cur):
                return _page("fair/unavailable.html", 503, message=UNAVAILABLE)
            dataset_id = store.dataset_by_identifier(cur, identifier_text, g.user)
            if dataset_id is None:
                abort(404)
            source = std_store.own_dataset(cur, dataset_id, g.user)
            if source is None:
                abort(404)
            view = store.load_view(cur, dataset_id, g.user, *_base())
            return fn(source, view)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        _rollback()
        log_failure(_log, "fair landing page", exc)
        return _page("fair/unavailable.html", 503, message=TRY_AGAIN)


@routes.get("/id/<identifier_text>")
@login_required(*ROLES)
def landing(identifier_text):
    def render(source, view):
        doc = jsonld.build(view)
        return _page("fair/landing.html", source=source, view=view, jsonld=doc, licence=sources.licence(
            view.metadata.licence) if view.metadata else None, export_problems=datacite.problems(view))
    return _landing_target(identifier_text, render)


@routes.get("/id/<identifier_text>/datacite.xml")
@login_required(*ROLES)
def datacite_xml(identifier_text):
    def render(source, view):
        try:
            body = datacite.build_xml(view)
        except datacite.ExportError:
            abort(409)
        return Response(body, mimetype="application/xml", headers={
            "Content-Disposition": 'attachment; filename="datacite.xml"', "X-Content-Type-Options": "nosniff"})
    return _landing_target(identifier_text, render)


@routes.get("/id/<identifier_text>/dataset.jsonld")
@login_required(*ROLES)
def dataset_jsonld(identifier_text):
    import json

    def render(source, view):
        return Response(json.dumps(jsonld.build(view), indent=2), mimetype="application/ld+json", headers={
            "Content-Disposition": 'attachment; filename="dataset.jsonld"', "X-Content-Type-Options": "nosniff"})
    return _landing_target(identifier_text, render)
