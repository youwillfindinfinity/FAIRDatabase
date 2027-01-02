"""Routes of the pipeline demo plugin. See README.md."""
from __future__ import annotations

import logging

import click
from werkzeug.exceptions import HTTPException
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    has_request_context,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from kernel import audit, cards as kernel_cards, datasets as kernel_datasets, fl as kfl, guests, jobs as kernel_jobs, overlays, trace
from kernel.auth import login_required
from kernel.limits import limiter, user_key
from kernel.trace import PILLARS

from . import loading, prepare as prepare_data, recorder, study, study_link
from .datasets import generate as datasets_generate
from .mode import demo_mode, guest_accounts_enabled
from .prepare import BUDGET_SPENT
from .progress import board_state
from .story import load_stories

# Same tuple as roles_required in plugin.py; testers are denied any route that omits "tester".
DEMO_ROLES = ("admin", "curator", "accessor", "visualizer", "tester")

DATA_ROLES = ("admin", "curator", "tester")

_HASH_USED = {"HMAC-SHA256": "a keyed hash", "SHA-256": "a plain hash; an admin should set the pseudonym key"}
LINKED_SITE = "You already have the most copies of this site's sample data, so your newest copy was added."


def identifiers_noted(algorithm) -> str:
    """``algorithm``: how the stored patient numbers were checked to be hashed, or None when that cannot be told."""
    return (f"Thanks, noted. When the data was loaded, patient numbers were replaced by {_HASH_USED.get(algorithm, 'a hash')}. "
            "Names and other identifying columns are still in the loaded data (only you can see it). In the protected copy "
            "made in the GDPR track, names are always left out; other identifying details are made less precise or removed "
            "as you choose in the plan; a detail you leave unticked is copied unchanged.")


_log = logging.getLogger(__name__)
_mode_warned = False

routes = Blueprint("pipeline_demo_routes", __name__, cli_group=None)

trace.add_listener(recorder.on_trace)
guests.on_purge(recorder.purge_guest_owner)
overlays.register("pipeline_demo/_study.html", study.recorder_visible)      # first: it listens to what the overlay reports
overlays.register("pipeline_demo/_overlay.html", recorder.overlay_visible)
routes.after_app_request(recorder.flush_events)
kernel_datasets.register_hidden_tables(loading.hidden_provider)

def budget_advice(cur, owner_id, dataset_ids, left):
    """For a training run of a demo session's datasets refused for a used-up budget: how to get going again."""
    session_id = session.get("demo_session_id") if has_request_context() else None
    if session_id is None or not any(loading.in_session_lineage(cur, session_id, owner_id, i) for i in dataset_ids):
        return None
    start_over = ("start over: in the pipeline demo, start the federated learning track, choose \"Start with fresh "
                  "data\" and train on those new datasets.")
    if left >= kfl.MIN_RUN_EPSILON:
        return f"You can choose a smaller epsilon, or {start_over}"
    return f"To train again, {start_over}"


kfl.register_budget_advice(budget_advice)

PILLAR_LABELS = {
    "intake": "Data intake",
    "standardisation": "Standardisation",
    "fair": "FAIR",
    "gdpr": "GDPR",
    "fl": "Federated learning",
    "finale": "All four",
}


def _session_context():
    """(session row, story, completed slugs) for the current demo session, or None."""
    session_id = session.get("demo_session_id")
    if session_id is None:
        return None
    try:
        row = recorder.load_session(g.db, session_id)
    except (FileNotFoundError, PermissionError):
        session.pop("demo_session_id", None)
        return None
    story = load_stories().get(row["story_slug"])
    if str(row["owner_id"]) != str(g.user) or row["ended_at"] is not None or story is None:
        session.pop("demo_session_id", None)
        return None
    return row, story, recorder.completed_missions(g.db, session_id)


def _demo_session_open():
    try:
        return _session_context() is not None
    except Exception:  # noqa: BLE001 — the card must never break the dashboard
        recorder._safe_rollback(g.db)
        return False


@routes.app_context_processor
def _demo_template_context():
    ctx = {"demo_session_open": _demo_session_open, "study_open": study.enabled()}
    if study.recorder_visible():
        ctx.update(study_token=study.token(), study_page_label=study.page_label(), study_max_rows=study.MAX_ROWS)
    return ctx


kernel_cards.register("pipeline_demo/_dashboard_card.html", lambda: bool(session.get("user")))


def _warn_guest_mode_mismatch():
    global _mode_warned
    if not _mode_warned and guest_accounts_enabled() and demo_mode() != "hosted":
        _mode_warned = True
        _log.warning("Guest accounts are on but FAIRDB_DEMO_MODE is not 'hosted'; guests are "
                     "kept in hosted mode, but set FAIRDB_DEMO_MODE=hosted for a public demo.")


def _quietly(read, default):
    """A read the start page can do without: a missing table or a database error must not break it."""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001
        recorder._safe_rollback(g.db)
        _log.warning("the start page could not read the progress: %s", type(exc).__name__)
        return default


def _cards(logged_in):
    """One entry per world: its run-through card and its track cards, with the user's progress."""
    stories = load_stories()
    mode = "hosted" if logged_in and guests.is_guest_account() else demo_mode()
    progress = _quietly(lambda: recorder.latest_progress(g.db, g.user), {}) if logged_in else {}

    def card(story, reusable):
        slugs = {m.slug for m in story.missions() if mode == "local" or not m.local_only}
        rows, spent = None, False
        if reusable.get(story.starts_from):
            rows, spent = _quietly(lambda: loading.continuable(g.db, g.user, story, reusable), (None, False))
        return {"story": story, "minutes": story.main_minutes(mode), "total": len(slugs),
                "done": len(slugs & progress.get(story.slug, set())),
                "can_continue": bool(rows), "note": BUDGET_SPENT if spent else None}

    worlds = []
    for world in sorted((s for s in stories.values() if s.track is None), key=lambda s: s.title):
        reusable = {}
        if logged_in and world.tracks and getattr(g, "role", None) != "accessor":
            reusable = _quietly(lambda: loading.reusable_datasets(g.db, g.user, world), {})
        worlds.append({"run": card(world, {}), "tracks": [card(stories[slug], reusable) for slug in world.tracks]})
    return worlds


def _render_start(logged_in):
    _warn_guest_mode_mismatch()
    return render_template(
        "pipeline_demo/start.html",
        base_template="dashboard/layout.html" if logged_in else "auth/login_layout.html",
        worlds=_cards(logged_in),
        logged_in=logged_in,
        mode=demo_mode(),
        guest_accounts=guest_accounts_enabled(),
        active_session=session.get("demo_session_id") if logged_in and _session_context() else None,
        pillar_labels=PILLAR_LABELS,
        user_email=session.get("email", "") if logged_in else "",
    )


@routes.get("/")
def start():
    """Public start page. Signed-in users go to /stories, which checks their session and role."""
    if session.get("user"):
        return redirect(url_for("pipeline_demo_routes.stories"))
    return _render_start(logged_in=False)


@routes.get("/stories")
@login_required(*DEMO_ROLES)
def stories():
    return _render_start(logged_in=True)


def _fresh_copy_refusal(story, keep):
    """The sentence to show when starting this track would copy the sample data beyond the cap, else None. Asked before the
    open session is ended; ``loading.load_sites`` checks again under a lock."""
    if story.starts_from == "none" or getattr(g, "role", None) == "accessor":
        return None

    def check():
        rows, _ = loading.continuable(g.db, g.user, story)
        if keep and rows:
            return None
        with g.db.cursor() as cur:
            if not loading.copies_at_cap(cur, g.user, story, loading.main_sites(story)):
                return None
        return loading.TOO_MANY_CONTINUE if rows else loading.TOO_MANY

    return _quietly(check, None)


@routes.post("/sessions")
@login_required(*DEMO_ROLES)
@limiter.limit("20 per minute", key_func=user_key)
def start_session():
    slug = (request.form.get("story") or "").strip()
    story = load_stories().get(slug)
    if story is None or not story.available:
        abort(400, description="Unknown story")
    keep = request.form.get("data") == "keep"
    refusal = _fresh_copy_refusal(story, keep)
    if refusal:
        flash(refusal, "warning")
        return redirect(url_for("pipeline_demo_routes.stories"))
    mode = "hosted" if guests.is_guest_account() else demo_mode()
    if g.role == "visualizer":
        # By design the promotion is committed on its own, before the session starts.
        # A double submit can find the role already changed by the first request.
        if guests.promote_to_tester(g.user) or guests.is_already_tester(g.user):
            g.role = "tester"
        else:
            flash("Your account could not be given tester rights on this database, "
                  "so some demo steps may not be available. An admin can help.", "warning")
    try:
        session_id = recorder.start_session(g.db, g.user, slug, mode, commit=False)
        audit.record("pipeline_demo_sessions", actor=g.user, action="create",
                     after={"id": session_id, "story": slug})
        g.db.commit()
    except Exception:
        recorder._safe_rollback(g.db)
        raise
    session["demo_session_id"] = session_id       # before preparing: its events belong to this session
    if story.starts_from != "none":
        if g.role in DATA_ROLES:
            for category, message in prepare_data.prepare(g.db, session_id, g.user, story, keep):
                flash(message, category)
        else:
            flash("This track's data could not be prepared: the accessor role cannot change data.", "warning")
    return redirect(url_for("pipeline_demo_routes.board"))


@routes.post("/sessions/end")
@login_required(*DEMO_ROLES)
def end_session():
    session_id = session.pop("demo_session_id", None)
    if session_id is not None:
        try:
            if recorder.end_session(g.db, session_id, g.user, commit=False):
                audit.record("pipeline_demo_sessions", actor=g.user, action="update",
                             after={"id": session_id, "ended": True})
            g.db.commit()
        except Exception:
            recorder._safe_rollback(g.db)
            raise
    return redirect(url_for("pipeline_demo_routes.start"))


@routes.post("/history/delete")
@login_required(*DEMO_ROLES)
def delete_history():
    """Right to erasure: delete all of the user's demo sessions, their events and progress."""
    try:
        with g.db.cursor() as cur:
            ids = loading.demo_dataset_ids(cur, g.user)              # read first: the FAIR rows are checked afterwards
            dropped = loading.drop_user_demo_datasets(cur, g.user)   # before the sessions: the markers go with them
            loading.assert_fair_erased(cur, ids)                     # FAIR rows go with their dataset; leftovers stop it
            loading.assert_gdpr_erased(cur, ids, g.user)                 # so do the GDPR rows
            recorder.purge_owner(cur, g.user)
        audit.record("pipeline_demo_sessions", actor=g.user, action="delete",
                     after={"owner": str(g.user), "all": True, "datasets": dropped})
        g.db.commit()
    except (loading.DerivedLookupFailed, loading.kf.EraseIncomplete, loading.kg.EraseIncomplete):
        recorder._safe_rollback(g.db)
        _log.exception("deleting the demo history stopped: the copies or the FAIR rows could not be fully removed")
        flash("Your demo history could not be fully deleted; nothing was removed. Try again or ask an admin.",
              "warning")
        return redirect(url_for("pipeline_demo_routes.start"))
    except Exception:
        recorder._safe_rollback(g.db)
        raise
    session.pop("demo_session_id", None)
    return redirect(url_for("pipeline_demo_routes.start"))


def _require_data_role():
    """Loading data needs a role that owns data: admin, curator or tester."""
    role = getattr(g, "role", None)
    if role == "accessor":
        abort(403, description="The accessor role cannot change data; use a curator or tester account")
    if role not in DATA_ROLES:
        abort(403, description="Start a story first; that gives you tester rights")


NOT_PREPARED = "The demo files could not be prepared on this server; ask an admin."


def _load_failed(exc):
    """Flash a plain message for a failed load; the detail (it may hold server paths) goes to the log."""
    recorder._safe_rollback(g.db)
    if isinstance(exc, (loading.NotSetUp, loading.TooManyCopies)):
        flash(str(exc), "warning")
    else:
        _log.warning("loading the demo data failed: %s", exc)
        flash(NOT_PREPARED, "warning")
    return _board()


def _board():
    return redirect(url_for("pipeline_demo_routes.board"))


def _load(roles, need_main=False):
    _require_data_role()
    ctx = _session_context()          # the session id comes from the Flask session, owner-checked
    if ctx is None:
        return redirect(url_for("pipeline_demo_routes.start"))
    row, story, _ = ctx
    if story.dataset not in datasets_generate.GENERATORS:
        abort(400, description="This story has no ready-made data.")
    if need_main and not any(d["role"] in ("main", "party") for d in loading.session_datasets(g.db, row["id"])):
        flash("Load the data first.", "warning")
        return _board()
    try:
        created = loading.load_sites(g.db, row["id"], g.user, story, roles)
    except loading.LoadError as exc:
        return _load_failed(exc)
    except Exception:  # noqa: BLE001 — a plain message, the detail goes to the log
        recorder._safe_rollback(g.db)
        _log.exception("loading the demo data failed")
        flash("The data could not be loaded. Please try again.", "warning")
        return _board()
    if any(made is None for _, made in created):
        flash(LINKED_SITE, "info")
    else:
        flash(f"Loaded {len(created)} dataset(s)." if created else "The data is already loaded.", "info")
    return _board()


@routes.post("/datasets/load")
@login_required(*DEMO_ROLES)
def load_datasets():
    return _load(("main", "party"))


@routes.post("/datasets/add-site")
@login_required(*DEMO_ROLES)
def add_site():
    return _load(("held_back",), need_main=True)


@routes.post("/datasets/use-example")
@login_required(*DEMO_ROLES)
def use_example():
    """Load one example file of the current story, server-side (a browser cannot prefill a file input)."""
    _require_data_role()
    ctx = _session_context()
    if ctx is None:
        return redirect(url_for("pipeline_demo_routes.start"))
    row, story, _ = ctx
    try:
        if story.dataset in datasets_generate.GENERATORS:
            datasets_generate.ensure_materialised(story.dataset)
    except (datasets_generate.MaterialiseError, OSError) as exc:
        return _load_failed(exc)
    try:
        path = datasets_generate.resolve_example(request.form.get("example", ""))
    except (ValueError, OSError):
        abort(400, description="Unknown example file")
    match = [s for s, p in datasets_generate.site_files(story.dataset)
             if p.resolve() == path] if story.dataset in datasets_generate.GENERATORS else []
    if not match:
        abort(400, description="That file does not belong to this story")
    try:
        done = loading.load_site_file(g.db, row["id"], g.user, story, match[0], path)
    except loading.LoadError as exc:
        return _load_failed(exc)
    except Exception:  # noqa: BLE001
        recorder._safe_rollback(g.db)
        _log.exception("loading the example file failed")
        flash("The file could not be loaded. Please try again.", "warning")
        return _board()
    if done == "linked":
        flash(LINKED_SITE, "info")
    else:
        flash(f"Loaded {match[0].name}." if done else f"{match[0].name} is already loaded.", "info")
    return _board()


def _hash_used(row, story, dataset_id):
    """The algorithm of this dataset's stored patient numbers, checked as the drawer does, or None."""
    try:
        dataset = next(d for d in loading.session_datasets(g.db, row["id"]) if d["dataset_id"] == dataset_id)
        with g.db.cursor() as cur:
            found = loading.pseudonym_example(cur, g.user, story, dataset)
    except Exception as exc:  # noqa: BLE001 — the message then says "a hash"
        recorder._safe_rollback(g.db)
        _log.warning("could not check how patient numbers were stored: %s", type(exc).__name__)
        return None
    return found[1] if found else None


@routes.route("/datasets/<int:dataset_id>/identifiers", methods=["GET", "POST"])
@login_required(*DEMO_ROLES)
def dataset_identifiers(dataset_id):
    """Which columns of a dataset loaded in this session can identify people (names and kinds only)."""
    ctx = _session_context()
    if ctx is None:
        return redirect(url_for("pipeline_demo_routes.start"))
    row, story, _ = ctx
    try:
        with g.db.cursor() as cur:
            main = loading.dataset_in_session(cur, row["id"], g.user, dataset_id)
            if main is None:
                abort(404)
            hits = loading.identifier_hits(cur, g.user, main)
            first_time = (request.method == "POST" and request.form.get("reviewed") == "on"
                          and not loading.identifiers_already_reviewed(cur, row["id"], dataset_id))
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        recorder._safe_rollback(g.db)
        _log.exception("identifier detection failed")
        flash("The columns could not be checked. Please try again.", "warning")
        return _board()
    if request.method == "POST":
        if request.form.get("reviewed") != "on":
            abort(400, description="Please confirm that you reviewed the columns.")
        if first_time:
            counts = {k: sum(h.kind == k for h in hits) for k in ("direct", "quasi", "special")}
            trace.emit("intake.identifiers_reviewed",
                       plain="You reviewed which columns can identify people.",
                       technical={"dataset_id": dataset_id, **counts}, pillar="intake")
            flash(identifiers_noted(_hash_used(row, story, dataset_id)), "info")
        else:
            flash("You have already confirmed this dataset.", "info")
        return _board()
    return render_template("pipeline_demo/identifiers.html", hits=hits, dataset_id=dataset_id,
                           user_email=session.get("email", ""))


def _announce_pending_work():
    """Let the features announce what finished while nothing was polling (a training run): their events are emitted now, once each."""
    try:
        kernel_jobs.announce(g.db, g.user)
    except Exception:  # noqa: BLE001 — the board must load
        recorder._safe_rollback(g.db)


@routes.get("/board")
@login_required(*DEMO_ROLES)
def board():
    ctx = _session_context()
    if ctx is None:
        return redirect(url_for("pipeline_demo_routes.start"))
    row, story, completed = ctx
    _announce_pending_work()
    if recorder.event_mark():               # something was announced: record it now, so this page shows what it completes
        recorder.flush_now()
        completed = completed | recorder.completed_missions(g.db, row["id"])
    state = board_state(story, completed, row["mode"])
    pillars = [p for p in PILLARS if any(a.pillar == p for a in story.acts)]
    pillar = request.args.get("pillar")
    if pillar not in pillars:
        pillar = None
    acts = []
    for act in story.acts:
        if pillar and act.pillar != pillar:
            continue
        unlocked = act.slug in state.unlocked_acts
        missions = []
        for m in act.missions:
            if m.local_only and row["mode"] == "hosted":
                continue
            status = ("done" if m.slug in completed
                      else "current" if m.slug == state.current_mission
                      else "open" if unlocked else "locked")
            missions.append({"m": m, "status": status})
        acts.append({"act": act, "unlocked": unlocked, "missions": missions})
    current = story.mission(state.current_mission) if state.current_mission else None
    has_data = story.dataset in datasets_generate.GENERATORS
    files_error = False
    if has_data:
        try:
            datasets_generate.ensure_materialised(story.dataset)      # lazily, as on any first use
        except (datasets_generate.MaterialiseError, OSError) as exc:
            _log.warning("the demo files could not be prepared: %s", exc)
            files_error = True
    # Full server paths only for a person on their own machine; hosted demos and guests see names.
    show_paths = demo_mode() == "local" and not guests.is_guest_account()
    examples = ([{"site": ref.name, "role": ref.role, "path": str(p.resolve()) if show_paths else p.name}
                 for ref, p in datasets_generate.site_files(story.dataset)] if has_data else [])
    datasets = loading.session_datasets(g.db, row["id"])
    versions = loading.standardised_versions(g.db, row["id"])
    # Show me points at the first dataset without a standardised copy (a site added later), else at the first one;
    # for the unit mission, at the first one that needs a conversion
    guide_dataset_id = next((d["dataset_id"] for d in datasets if d["dataset_id"] not in versions),
                            datasets[0]["dataset_id"] if datasets else None)
    if datasets and current is not None and current.event == "standardise.units_harmonised":
        guide_dataset_id = loading.unit_conversion_dataset(
            g.db, g.user, [d["dataset_id"] for d in datasets]) or guide_dataset_id
    # FAIR scores use the standardisation of Act 2: Show me points at the first dataset that has a standardised copy
    fair_guide_dataset_id = next((d["dataset_id"] for d in datasets if d["dataset_id"] in versions),
                                 datasets[0]["dataset_id"] if datasets else None)
    # GDPR works on the standardised copy when there is one (ISO dates, one unit); Show me points at the first such dataset
    gdpr_targets = {d["dataset_id"]: versions.get(d["dataset_id"]) or d["dataset_id"] for d in datasets}
    gdpr_guide_dataset_id = next((d["dataset_id"] for d in datasets if d["dataset_id"] in versions),
                                 datasets[0]["dataset_id"] if datasets else None)
    return render_template(
        "pipeline_demo/board.html",
        datasets=datasets,
        versions=versions,
        guide_dataset_id=guide_dataset_id,
        fair_guide_dataset_id=fair_guide_dataset_id,
        gdpr_targets=gdpr_targets, gdpr_guide_dataset_id=gdpr_guide_dataset_id,
        fl_available="horizontal_fl_routes" in current_app.blueprints,
        protected=loading.protected_copies(g.db, g.user, list(gdpr_targets.values())),
        fair_scores=loading.fair_scores(g.db, g.user, [d["dataset_id"] for d in datasets]),
        has_data=has_data,
        files_error=files_error,
        examples=examples,
        story=story,
        state=state,
        acts=acts,
        current=current,
        pillar=pillar,
        pillars=pillars,
        pillar_labels=PILLAR_LABELS,
        user_email=session.get("email", ""),
    )


def _guide_json(mission):
    """The mission's Show me steps as plain story strings (never user data)."""
    return [
        {"page": g.page, "selector": g.selector, "say": g.say, "action": g.action, "value": g.value}
        for g in mission.guide
    ]


def _side_guides(story, cur, completed, mode):
    """Show me steps of the unfinished side missions in the current act (story strings only)."""
    if cur is None and not story.track:
        return []
    out = []
    for m in (story.act_of(cur.slug) if cur else story.acts[0]).missions:     # a finished track keeps its one act
        if m.kind != "side" or m.slug in completed or not m.guide:
            continue
        if m.local_only and mode != "local":
            continue
        out.append({"mission": m.slug, "title": m.title, "steps": _guide_json(m)})
    return out


@routes.get("/api/state")
@login_required(*DEMO_ROLES)
def api_state():
    ctx = _session_context()
    if ctx is None:
        return jsonify({"active": False})
    row, story, completed = ctx
    st = board_state(story, completed, row["mode"])
    cur = story.mission(st.current_mission) if st.current_mission else None
    return jsonify({
        "active": True,
        "story": {"slug": story.slug, "title": story.title, "track": bool(story.track)},
        "completed": sorted(st.completed),
        "unlocked_acts": list(st.unlocked_acts),
        "missions_done": st.missions_done,
        "missions_total": st.missions_total,
        "badges": st.badges,
        "minutes_left_main": st.minutes_left_main,
        "current": None if cur is None else {
            "slug": cur.slug,
            "title": cur.title,
            "pillar": cur.pillar,
            "pillar_label": PILLAR_LABELS[cur.pillar],
            "briefing": cur.briefing,
            "hints": list(cur.hints),
            "act": story.act_of(cur.slug).title,
            "guide": _guide_json(cur),
        },
        "side_guides": _side_guides(story, cur, st.completed, row["mode"]),
    })


@routes.post("/api/pseudonyms/viewed")
@login_required(*DEMO_ROLES)
def pseudonyms_viewed():
    """The drawer was opened: record one patient number before and after pseudonymisation (once per session).

    The values go only into the event's data fields, which the owner sees in the drawer and the chat guide never gets.
    The answer says whether an event was recorded, never what it contains.
    """
    ctx = _session_context()
    if ctx is None:
        return jsonify({"emitted": False})
    row, story, _ = ctx
    try:
        with g.db.cursor() as cur:
            if loading.pseudonyms_already_viewed(cur, row["id"]):
                return jsonify({"emitted": False})
            datasets = [d for d in loading.session_datasets(g.db, row["id"]) if d["role"] in ("main", "party")]
            found = loading.pseudonym_example(cur, g.user, story, datasets[0]) if datasets else None
    except Exception as exc:  # noqa: BLE001 — the drawer must work without it
        recorder._safe_rollback(g.db)
        _log.warning("could not read a pseudonym example: %s", type(exc).__name__)
        return jsonify({"emitted": False})
    if found is None:
        return jsonify({"emitted": False})
    dataset_id, algorithm, before, after = found
    trace.emit("intake.pseudonyms_viewed",
               plain="You looked at how a patient number is stored: the number is replaced by a keyed hash "
                     "that cannot be turned back." if algorithm == "HMAC-SHA256" else
                     "You looked at how a patient number is stored. Here it is a plain hash: set "
                     "FAIRDB_PSEUDONYM_KEY so that guessing numbers and hashing them does not work.",
               technical={"dataset_id": dataset_id, "algorithm": algorithm,
                          "example_before": before, "example_after": after},
               data_fields=("example_before", "example_after"), pillar="intake")
    return jsonify({"emitted": True})


@routes.get("/api/events")
@login_required(*DEMO_ROLES)
def api_events():
    ctx = _session_context()
    if ctx is None:
        return jsonify({"events": []})
    row = ctx[0]
    latest = request.args.get("latest", type=int)
    if latest is not None:
        return jsonify({"events": recorder.events_latest(g.db, row["id"], latest)})
    after = request.args.get("after", default=0, type=int)
    return jsonify({"events": recorder.events_after(g.db, row["id"], after)})


@routes.get("/study")
@login_required(*DEMO_ROLES)
def study_page():
    """Agree to the usage recording, look at it, and share, download or delete it."""
    if not study.enabled():
        abort(404)
    return render_template("pipeline_demo/study.html", version=study.version(), demo_version=study.demo_version(),
                           columns=study.COLUMNS, info=study.INFO, can_share=study.can_share(),
                           shared_server=guests.is_guest_account() or demo_mode() == "hosted", user_email=session.get("email", ""))


@routes.post("/study/share")
@login_required(*DEMO_ROLES)
@limiter.limit("6 per minute", key_func=user_key)
def study_share():
    """Store a recording its owner decided to share. Nothing about the account is stored or logged with it."""
    if not study.can_share():
        abort(404)
    if (request.content_length or 0) > study.MAX_BYTES:
        return jsonify({"error": "This recording is too large to share here. You can download the file instead."}), 413
    try:
        return jsonify({"shared": study.save(study.check(request.get_json(silent=True)))})
    except study.StudyError as exc:
        return jsonify({"error": str(exc)}), 400


@routes.cli.command("demo-study-collect")
@click.option("--out", required=True, help="Folder for events.csv, missions.csv, recordings.csv and keys.csv.")
@click.option("--internal", is_flag=True, help="Also include files without permission to publish.")
def demo_study_collect_command(out, internal):
    """Merge the shared usage files for the analysis; only keys.csv holds the codes that link to the questionnaires."""
    folder = study.folder()
    if folder is None or not folder.is_dir():
        raise click.ClickException("FAIRDB_STUDY_DIR is not set or does not exist.")
    counts = study.collect(folder, out, publishable_only=not internal)
    click.echo(f"{counts['recordings']} recording(s) written to {out}. Left out: {counts['not_for_publication']} without "
               f"permission to publish, {counts['unreadable']} unreadable. keys.csv links them to the questionnaires: keep it apart.")


@routes.cli.command("demo-study-link")
@click.option("--questionnaires", type=click.Path(), help="CSV of the questionnaires, with the columns of the template.")
@click.option("--collected", type=click.Path(), help="Folder written by demo-study-collect.")
@click.option("--out", type=click.Path(), help="Folder for the linked tables.")
@click.option("--internal", is_flag=True, help="Also include forms without permission to publish.")
@click.option("--template", type=click.Path(), help="Only write an empty questionnaire file with the right columns.")
def demo_study_link_command(questionnaires, collected, out, internal, template):
    """Link questionnaires to recordings by the key people wrote down; keys that do not fit are listed, never guessed."""
    try:
        if template:
            study_link.write_template(template)
            click.echo(f"Empty questionnaire file written to {template}.")
            return
        if not (questionnaires and collected and out):
            raise click.UsageError("Give --questionnaires, --collected and --out, or --template.")
        c = study_link.link(questionnaires, collected, out, publishable_only=not internal)
    except (study_link.LinkError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{c['forms']} form(s): {c['linked']} linked ({c['linked_alone']} worked alone), {c['no_key']} without a key, "
               f"{c['problems']} key(s) to check in problems.csv, {c['no_consent']} without consent, "
               f"{c['not_for_publication']} without permission to publish. "
               f"Recordings without a linked form: {c['recordings_without_questionnaire']}.")


@routes.cli.command("demo-datasets")
def demo_datasets_command():
    """Write the demo datasets as CSV files and print where they are."""
    for path in datasets_generate.materialise():
        click.echo(str(path.resolve()))
