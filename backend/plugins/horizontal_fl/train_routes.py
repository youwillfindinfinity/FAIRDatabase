"""Training on datasets: the contract check, enrolling the sites' budgets, starting a run and following it.

/fl/train                  GET         — the page; opens on the owner's newest run and resumes following it
/fl/train/contract         POST (JSON) — build the training contract for the chosen datasets and target
/fl/train/enrol            POST (JSON) — give the chosen datasets' standardised versions a privacy budget
/fl/train/start            POST (JSON) — create a task and start the background run
/fl/tasks/<id>/progress    GET         — the rounds so far, the results; announces new rounds and the end as trace events

Everything reads the caller's own datasets only (an admin included): ``kernel.fl`` resolves ids through the owner's catalogue.
JSON requests carry no CSRF token by the app's design (a browser cannot send JSON cross-origin without permission), so the heavy
ones are rate limited per user and one run per user runs at a time. Every message is a fixed sentence written here or in the
module's own exception classes: an exception of any other kind (a stray ValueError may hold a data value) is answered with one
generic sentence and logged by class only.

What an epsilon covers here: each hospital's training rows and its DP-SGD updates. The contract's shared statistics (means,
standard deviations, counts) and the scores on the held-out rows are exact numbers and are NOT covered by it.
"""
from __future__ import annotations

import json
import logging
import re
import uuid

from flask import g, jsonify, render_template, request, session, url_for

from kernel import dp_budget, fl as kfl, jobs, trace
from kernel.auth import login_required
from kernel.guests import tester_arch_error, tester_budget_error, tester_cap_error, tester_task_limit_error
from kernel.limits import limiter, user_key

from . import db as fl_db, dpsgd, training

_log = logging.getLogger(__name__)
ROLES = ("admin", "curator", "tester")
NOT_READY = "Training on datasets is not set up on this database yet; ask an admin."
BUSY = "A training run of yours is still running. Wait for it to finish."
ONE_SITE = "At least two sites must be able to take part."
GENERIC = "Something went wrong. Please try again; if it keeps happening, ask an admin."
ONLY_NUMBERS = "Only a numeric target can be trained here yet; other kinds of target come with the other stories."
TOO_SMALL = (f"A site needs at least {dpsgd.MIN_TRAIN_PATIENTS} training patients with the target to take part "
             f"(about {int(dpsgd.MIN_TRAIN_PATIENTS * 1.25)} in all, since 20% are held out).")
USABLE = ("ok", "imputed")


def too_small_error(labels) -> str:
    """The fixed refusal sentence, naming the sites (their own labels) that are too small."""
    return f"{TOO_SMALL} Too small: {', '.join(labels)}."
ALREADY_RUN = "This task already has a training run. Create a new task to train again."
BAD_PREVIOUS = "The earlier run you named was not found."
MAX_ROUNDS = dpsgd.MAX_STEPS // dpsgd.DEFAULTS["local_steps"]          # rounds x local steps is capped: see dpsgd.MAX_STEPS
DEFAULTS = {"rounds": dpsgd.DEFAULTS["rounds"], "epsilon": kfl.DEFAULT_RUN_EPSILON}
FRESH_ADVICE = ("You can choose a smaller epsilon, or start over: in the pipeline demo, start the federated learning "
                "track, choose \"Start with fresh data\" and train on those new datasets.")
SAME_HOSPITAL = ("Two of the chosen datasets look like copies of the same hospital. Choose each hospital once: the same "
                 "patients would be counted and charged twice.")
_COPY_SUFFIX = re.compile(r"_[0-9a-f]{8}$")
FINISHED = ("completed", "stopped", "failed")


class RequestProblem(ValueError):
    """The request is not valid; the message is a fixed sentence written in this module."""


def _ids(payload):
    raw = payload.get("dataset_ids")
    if raw is None and payload.get("dataset_id") is not None:
        raw = [payload["dataset_id"]]
    if not isinstance(raw, list) or not all(isinstance(i, (int, str)) and not isinstance(i, bool) for i in raw):
        raise RequestProblem("dataset_ids must be a list of dataset ids.")
    try:
        return [int(i) for i in raw]
    except (TypeError, ValueError):
        raise RequestProblem("dataset_ids must be a list of dataset ids.") from None


def _number(payload, key, lo, hi, kind=float):
    try:
        x = kind(payload.get(key, DEFAULTS[key]))
    except (TypeError, ValueError, OverflowError):
        raise RequestProblem(f"{key} must be a number.") from None
    if not (lo <= x <= hi) or x != x:
        raise RequestProblem(f"{key} must be between {lo:g} and {hi:g}.")
    return x


def _settings(payload, role):
    """Only the rounds and epsilon are the user's to set: the clip, the batch, the learning rate and the steps are fixed defaults,
    chosen once on the generated data and never tuned on a user's dataset (see ``dpsgd``)."""
    s = training.Settings(rounds=_number(payload, "rounds", 1, MAX_ROUNDS, int), epsilon=_number(payload, "epsilon", 1.0, 10.0))
    cap = tester_cap_error(role, rounds=s.rounds)
    if cap:
        raise RequestProblem(cap)
    return s


def _fail(message, status=400, **extra):
    return jsonify({"error": message, **extra}), status


def _has(blueprint):
    from flask import current_app
    return blueprint in current_app.blueprints


def _problem_reply(exc):
    """The reply for an exception of this feature's own kinds; None for anything else (the caller answers GENERIC)."""
    if isinstance(exc, kfl.NotStandardised):
        return _fail(str(exc), tip=True, standardise_dataset_id=int(exc.dataset_id),
                     standardise_url=url_for("standardise_routes.map_columns", dataset_id=int(exc.dataset_id)) if _has("standardise_routes") else None)
    if isinstance(exc, (kfl.SiteProblem, kfl.ContractError, RequestProblem)):
        return _fail(str(exc))
    return None


def _generic(exc, what):
    g.db.rollback()
    _log.error("%s failed: %s", what, type(exc).__name__)
    return _fail(GENERIC, 500)


def _prepared(cur, payload):
    """``(contract, sites)`` for the payload's datasets. A single dataset can be split into simulated sites with ``site_column`` or
    ``n_sites``."""
    ids = _ids(payload)
    target = str(payload.get("target_concept") or payload.get("target") or "")
    if not target:
        raise RequestProblem("Choose a target.")
    if len(ids) == 1 and (payload.get("site_column") or payload.get("n_sites")):
        try:
            n = int(payload["n_sites"]) if payload.get("n_sites") else None
        except (TypeError, ValueError):
            raise RequestProblem("n_sites must be a whole number.") from None
        site = kfl.resolve(cur, ids[0], g.user)
        return kfl.build_from_sites(kfl.partition(site, site_column=payload.get("site_column") or None, n_sites=n), target)
    return kfl.prepare(cur, ids, g.user, target)


def _counts(contract):
    st = [s["status"] for s in contract["sites"]]
    return {"sites": len(st), "inputs": len(contract["inputs"]), "left_out": len(contract["left_out"]),
            "sites_ok": st.count("ok"), "sites_imputed": st.count("imputed"), "sites_left_out": st.count("left_out"), "sites_too_small": st.count("too_small"),
            "input_dim": int(contract["input_dim"])}


def _used_sites(contract, sites):
    return [(c, s) for c, s in zip(contract["sites"], sites) if c["status"] in USABLE]


def _previous(owner, payload, target, charge_ids):
    """The earlier run a new one is drawn next to: the one named (it must be the owner's), else the owner's newest completed run with
    the same target on a different number of sites."""
    named = payload.get("previous_task_id")
    if named is not None:
        try:
            named = str(uuid.UUID(str(named)))
        except (ValueError, AttributeError):
            raise RequestProblem(BAD_PREVIOUS) from None
        if fl_db.get_run(g.db, named, owner) is None:
            raise RequestProblem(BAD_PREVIOUS)
        return named
    if payload.get("compare", True) is False:
        return None
    last = fl_db.latest_completed_run(g.db, owner, target)
    if last and len(set(int(i) for i in last["dataset_ids"])) != len(set(charge_ids)):
        return str(last["task_id"])
    return None


def _used_up(cur, ids, owner, needed):
    """Has any site's chain an enrolled budget with less than ``needed`` left? Only decides which advice to add: never raises."""
    try:
        return any(x is not None and x + 1e-9 < needed for x in (kfl.remaining(cur, [i], owner) for i in ids))
    except Exception as exc:  # noqa: BLE001 — the class only
        _log.warning("could not read the remaining budgets: %s", type(exc).__name__)
        return False


def launch(cur, owner, payload, settings, task=None):
    """Check, create the task and the run row, and start the job. Returns a Flask reply. The cheap checks come first."""
    if not fl_db.runs_ready(cur):
        return _fail(NOT_READY, 503)
    if jobs.running(owner):
        return _fail(BUSY, 429)
    if task is not None and fl_db.has_run(g.db, task["id"]):
        return _fail(ALREADY_RUN)                       # before any change to the task
    if task is None:
        cap = tester_task_limit_error(g.role, g.db, owner)
        if cap:
            return _fail(cap)
    try:
        contract, sites = _prepared(cur, payload)
    except Exception as exc:  # noqa: BLE001 — own classes get their sentence, anything else the generic one
        return _problem_reply(exc) or _generic(exc, "preparing a run")
    if contract["target"]["task"] != "regression":
        return _fail(ONLY_NUMBERS)
    small = [c["label"] for c in contract["sites"] if c["status"] == "too_small"]
    if small:                    # the contract counts the training patients with the same helper the encoding keeps
        return _fail(too_small_error(small), too_small=small)
    used = _used_sites(contract, sites)
    if len(used) < 2:
        return _fail(ONE_SITE, contract=contract)
    cap = tester_cap_error(g.role, clients=len(used))
    if cap:
        return _fail(cap)
    site_datasets = [s["dataset_id"] for _, s in used]
    charge_ids = list(dict.fromkeys(site_datasets))
    task_id = created = None
    try:
        # Every hospital's noise is calibrated from its own size so that its training rows and SGD updates cost the epsilon chosen (the
        # contract's shared statistics and the held-out scores are outside it): the check is simply that every chain has that much left. No calibration here: it runs in the background job (about half a second per hospital size).
        problems = kfl.problems(cur, charge_ids, owner, settings.epsilon)
        if problems:
            message = problems[0]
            if _has("pipeline_demo_routes") and _used_up(cur, charge_ids, owner, settings.epsilon):
                message = f"{message} {FRESH_ADVICE}"
            return _fail(message, problems=problems, budget=True)
        previous = _previous(owner, payload, contract["target"]["concept"], charge_ids)
        data = []
        for _, s in used:
            X, y, _i = kfl.encode_site(contract, s["header"], s["train"])
            Xt, yt, _j = kfl.encode_site(contract, s["header"], s["test"])
            data.append(training.SiteData(s["label"], X, y, Xt, yt))
        arch = {"input_dim": contract["input_dim"], "hidden_dims": [], "output_dim": 1, "task": "regression", "contract": contract}
        cap = tester_arch_error(g.role, arch)
        if cap:
            return _fail(cap)
        if task is None:
            task_id = fl_db.create_task(
                g.db, algorithm="dpsgd", rounds_total=settings.rounds, mu=0.0, dp_epsilon=settings.epsilon, dp_delta=settings.delta,
                dp_noise_mult=None, dp_clip_norm=settings.clip, simulation=True, sim_alpha=0.5, sim_n_clients=len(data),
                model_arch=arch, created_by=owner, dataset_id=charge_ids[0])
            created = task_id
        else:
            task_id = task["id"]
            with g.db.cursor() as c2:
                c2.execute("UPDATE _fd.fl_tasks SET model_arch = %s::jsonb, dataset_id = %s, sim_n_clients = %s, dp_noise_mult = NULL, "
                           "dp_clip_norm = %s WHERE id = %s",
                           (json.dumps(arch), charge_ids[0], len(data), settings.clip, task_id))
            g.db.commit()
        fl_db.create_run(g.db, task_id, owner, charge_ids, contract, previous)
        spec = {"task_id": task_id, "owner_id": owner, "charge_ids": charge_ids, "site_datasets": site_datasets, "sites": data,
                "settings": settings, "target_scale": contract["target"].get("std") or 1.0}
        from . import runner                      # imported here: it is only needed when a run starts
        if not jobs.start(owner, runner.run_job, spec):
            if task is None:
                fl_db.delete_task(g.db, task_id)              # a task that never started must not count toward the tester cap
            else:
                fl_db.set_task_status(g.db, task_id, "failed")
            return _fail(BUSY, 429)
        return jsonify({"task_id": task_id, "status": "running", "sites": len(data), "rounds": settings.rounds,
                        "epsilon": settings.epsilon, "previous_task_id": previous}), 202
    except Exception as exc:  # noqa: BLE001
        if created:                                    # a task this request made and never started must not count toward the tester cap
            try:
                g.db.rollback()
                fl_db.delete_task(g.db, created)
            except Exception as exc2:  # noqa: BLE001
                _log.error("could not remove the unstarted task: %s", type(exc2).__name__)
        return _problem_reply(exc) or _generic(exc, "starting a run")


def _copies_warning(cur, payload):
    """A warning (never a refusal) when two chosen datasets carry the same name apart from the suffix of a copy."""
    ids = set(_ids(payload))
    names = [_COPY_SUFFIX.sub("", d["name"]) for d in kfl.lineages(cur, g.user) if d["id"] in ids]
    return SAME_HOSPITAL if len(names) != len(set(names)) else None


def _datasets(cur):
    """One entry per dataset lineage of the user (the newest protected copy, else the standardised one, else the original)."""
    out = []
    for d in kfl.lineages(cur, g.user):
        out.append({"id": d["id"], "name": d["name"], "ready": d["ready"], "reads": d["reads"],
                    "standardise_url": None if d["ready"] or not _has("standardise_routes")
                    else url_for("standardise_routes.map_columns", dataset_id=d["id"])})
    return out


def register(routes):
    jobs.add_announcer(announce_pending)

    @routes.get("/train")
    @login_required(*ROLES)
    def train_page():
        resume = None
        try:
            with g.db.cursor() as cur:
                datasets = _datasets(cur)
                ready = fl_db.runs_ready(cur)
            if ready:
                jobs.announce(g.db, g.user)           # a run that finished while nothing was polling is announced now
                last = fl_db.latest_run(g.db, g.user)
                if last:
                    resume = str(last["task_id"])
        except Exception as exc:  # noqa: BLE001 — the class only
            g.db.rollback()
            _log.error("opening the training page failed: %s", type(exc).__name__)
            datasets, ready = [], False
        return render_template("horizontal_fl/train.html", datasets=datasets, targets=kfl.target_concepts(), ready=ready,
                               defaults=DEFAULTS, max_rounds=MAX_ROUNDS, resume_task=resume,
                               user_email=session.get("email"), current_path=request.path)

    @routes.post("/train/contract")
    @login_required(*ROLES)
    @limiter.limit("12 per minute", key_func=user_key)
    def train_contract():
        payload = request.get_json(silent=True) or {}
        try:
            with g.db.cursor() as cur:
                contract, sites = _prepared(cur, payload)
                warning = _copies_warning(cur, payload)
        except Exception as exc:  # noqa: BLE001
            return _problem_reply(exc) or _generic(exc, "checking the contract")
        counts = _counts(contract)
        trace.emit("fl.contract_checked",
                   plain=f"The training contract was checked: {counts['sites_ok'] + counts['sites_imputed']} of {counts['sites']} "
                         f"sites can take part, with {counts['inputs']} inputs"
                         + (f"; {counts['sites_too_small']} site{'s' if counts['sites_too_small'] != 1 else ''} too small to train on." if counts["sites_too_small"] else "."),
                   technical=dict(counts, contract=kfl.drawer_json(contract)), data_fields=("contract",), pillar="fl")
        return jsonify({"warning": warning, "contract": contract, "sites": [{"dataset_id": s["dataset_id"], "kind": s["kind"]} for s in sites]})

    @routes.post("/train/enrol")
    @login_required(*ROLES)
    @limiter.limit("12 per minute", key_func=user_key)
    def train_enrol():
        payload = request.get_json(silent=True) or {}
        try:
            ids = _ids(payload)
            try:
                total = float(payload.get("total_budget", 20.0))
            except (TypeError, ValueError, OverflowError):
                raise RequestProblem("total_budget must be a number.") from None
            if not (0 < total <= 1000) or total != total:
                raise RequestProblem("total_budget must be a positive number.")
            cap = tester_budget_error(g.role, total)
            if cap:
                raise RequestProblem(cap)
            with g.db.cursor() as cur:
                found = [kfl.locate(cur, i, g.user) for i in ids]
            done = []
            for f in found:
                dp_budget.enroll_dataset(g.db, f["std_id"], total)
                done.append(f["std_id"])
        except Exception as exc:  # noqa: BLE001
            reply = _problem_reply(exc)
            if reply:
                return reply
            g.db.rollback()
            _log.error("enrolling for training failed: %s", type(exc).__name__)
            return _fail("The privacy budget could not be set. The budget table may not be set up on this database yet; ask an admin.", 503)
        return jsonify({"enrolled": done, "total_budget": total})

    @routes.post("/train/start")
    @login_required(*ROLES)
    @limiter.limit("6 per minute", key_func=user_key)
    def train_start():
        payload = request.get_json(silent=True) or {}
        try:
            settings = _settings(payload, g.role)
            with g.db.cursor() as cur:
                return launch(cur, g.user, payload, settings)
        except Exception as exc:  # noqa: BLE001
            return _problem_reply(exc) or _generic(exc, "starting a run")

    @routes.get("/tasks/<task_id>/progress")
    @login_required("admin", "curator", "accessor", "visualizer", "tester")
    @limiter.limit("240 per minute", key_func=user_key)
    def task_progress(task_id):
        from .routes import _load_task_authorized
        task, err = _load_task_authorized(task_id)
        if err:
            return err
        run = fl_db.get_run(g.db, task_id)
        if run is None:
            return _fail("This task has no training run.", 404)
        if task["status"] in ("pending", "running") and fl_db.mark_stale(g.db, task_id, jobs.STALE_SECONDS):
            task = fl_db.get_task(g.db, task_id)
            run = fl_db.get_run(g.db, task_id)
        if str(run["owner_id"]) == str(g.user):
            _announce(g.db, task, run)
        previous = None
        if run.get("previous_task_id"):
            prev = fl_db.get_run(g.db, str(run["previous_task_id"]), run["owner_id"])
            if prev:
                previous = {"task_id": str(run["previous_task_id"]), "sites": _site_count(prev["contract"]), "results": prev["results"],
                            "rounds": prev["rounds"]}
        return jsonify({"task_id": task_id, "status": task["status"], "rounds_total": task["rounds_total"],
                        "rounds_done": task["rounds_done"], "rounds": run["rounds"], "contract": run["contract"],
                        "results": run["results"], "stop_reason": run["stop_reason"], "previous": previous,
                        "dp": {"epsilon": task["dp_epsilon"], "delta": task["dp_delta"], "clip_norm": task["dp_clip_norm"],
                               "noise_multiplier": task["dp_noise_mult"]}})


def _site_count(contract):
    return sum(1 for s in contract.get("sites", []) if s.get("status") in USABLE)


def announce_pending(db, owner):
    """Announce the rounds and the end of the owner's runs that finished while nothing was polling (the board and the training page
    call this when they load; ``kernel.jobs.announce``)."""
    with db.cursor() as cur:
        if not fl_db.runs_ready(cur):
            return
    for task, run in fl_db.runs_to_announce(db, owner):
        if task and run:
            _announce(db, task, run)


def _announce(db, task, run):
    """Emit the trace events of rounds and of the end that no request announced yet (an atomic claim: once each)."""
    finished = task["status"] in FINISHED
    first, last, claim_finish = fl_db.claim_announcements(db, task["id"], len(run["rounds"]), finished)
    for entry in run["rounds"][first - 1:last]:
        tech = {"task_id": str(task["id"]), "round": int(entry["round"]), "rounds": int(task["rounds_total"]),
                "clip_norm": float(entry["clip_norm"]), "noise_multiplier": float(entry["noise_multiplier"]),
                "noise_multiplier_min": float(entry.get("noise_multiplier_min", entry["noise_multiplier"])),
                "sigma": float(entry["sigma"]), "sampling_rate": float(entry["sampling_rate"]), "batch": int(entry["batch"]),
                "local_steps": int(entry["local_steps"]), "epsilon_round": float(entry["epsilon_round"]),
                "epsilon_total": float(entry["epsilon_total"])}
        for k in ("rmse", "r2"):                       # a classification run has no RMSE or R2: the fields are left out, not zero
            if entry.get(k) is not None:
                tech[k] = float(entry[k])
        trace.emit("fl.round_finished",
                   plain=f"Round {entry['round']} of {task['rounds_total']} finished: every hospital took {entry['local_steps']} steps "
                         f"of DP-SGD on its own patients, each patient's gradient clipped to norm {entry['clip_norm']:g} and noise of std "
                         f"{entry.get('sigma_min', entry['sigma']):.3g} to {entry['sigma']:.3g} (set from each hospital's own size) added at the "
                         f"hospital before anything was sent; the most any hospital was charged this round is "
                         f"{entry['epsilon_round']:.3g} of epsilon (replace-one patient).",
                   technical=tech, pillar="fl")
    if claim_finish:
        sites = _site_count(run["contract"])
        eps = float(run["rounds"][-1]["epsilon_total"]) if run["rounds"] else 0.0
        status = task["status"] if task["status"] in FINISHED else "failed"
        trace.emit("fl.training_finished",
                   plain=f"Training {status}: {len(run['rounds'])} rounds on {sites} sites, epsilon {eps:.3g} spent at the most-charged hospital (for its training rows and updates; the shared statistics and the held-out scores are outside it).",
                   technical={"task_id": str(task["id"]), "dataset_id": int(run["dataset_ids"][0]), "kind": "horizontal",
                              "status": status, "sites": int(sites), "rounds": len(run["rounds"]), "epsilon_spent": eps},
                   pillar="fl")
        if run.get("previous_task_id") and status == "completed":
            prev = fl_db.get_run(db, str(run["previous_task_id"]), run["owner_id"])
            if prev and sites > _site_count(prev["contract"]):
                trace.emit("fl.site_added", plain=f"A site joined: the model was trained again on {sites} sites.",
                           technical={"task_id": str(task["id"]), "sites": int(sites)}, pillar="fl")
