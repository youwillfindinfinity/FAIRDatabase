"""
routes.py — horizontal federated-learning plugin blueprint.

Mounted by the plugin loader at url_prefix="/fl" (declared in plugin.py).

/fl/ui                                GET  — FL dashboard UI (login required)
/fl/tasks                             POST — create FL task / GET — list tasks
/fl/tasks/<id>                        GET  — task status
/fl/tasks/<id>/cancel                 POST — cancel a task
/fl/tasks/<id>/rounds                 GET  — list rounds
/fl/tasks/<id>/rounds/<n>/gradients   POST — submit encrypted client update
/fl/tasks/<id>/model                  GET  — latest aggregated weights
/fl/tasks/<id>/simulate               POST — run all rounds in-process (sim)
/fl/tasks/<id>/export                 GET  — export task config + round log
/fl/tasks/<id>/export-params          POST — export weights as PBPK param set

Migrated from src/federated/ (migration plan Phase 5). All imports are from
``kernel.*`` or this plugin; the PBPK hand-off goes over HTTP (guide §3).
"""
import csv
import io
import json
import logging

import numpy as np
import requests
from flask import (
    Blueprint, Response, current_app, g, jsonify, render_template, request,
    session,
)

from kernel import env as kernel_env
from kernel import gdpr as kgdpr
from kernel.auth import login_required
from kernel.guests import on_purge, tester_arch_error, tester_cap_error, tester_task_limit_error
from kernel.rbac import assert_can_modify_dataset
from kernel.crypto import decrypt_weights
from kernel.privacy import (
    add_gaussian_noise_dp,
    clip_gradients,
)

from . import db as fl_db, dp_round

routes = Blueprint("horizontal_fl_routes", __name__)
on_purge(fl_db.purge_user_tasks)
_log = logging.getLogger(__name__)


def _load_task_authorized(task_id):
    """Fetch a task and enforce per-task ownership.

    Admins access any task; every other role may only access tasks they
    created. There is no cross-user grant table for FL, so a non-owner
    non-admin is rejected.

    Returns ``(task, None)`` on success or ``(None, error_response)`` where
    ``error_response`` is a ready-to-return Flask ``(body, status)`` tuple.
    """
    task = fl_db.get_task(g.db, task_id)
    if task is None:
        return None, (jsonify({"error": "Task not found"}), 404)
    owner = task.get("created_by")
    if owner is not None and str(owner) == str(g.user):
        return task, None
    # A task bound to datasets (it has a run, or a dataset) is its owner's alone: an admin is no exception, because it was made from
    # the owner's data (and may be demo data that nobody else may see). Legacy tasks without a dataset keep the admin access.
    if g.role == "admin" and not _is_bound(task):
        return task, None
    return None, (jsonify({"error": "Forbidden"}), 403)


def _is_bound(task) -> bool:
    if task.get("dataset_id") is not None:
        return True
    try:
        return fl_db.has_run(g.db, task["id"])
    except Exception:  # noqa: BLE001 — the runs table may not exist: then no task has a run
        g.db.rollback()
        return False


def _internal_base_url():
    """Base URL this app reaches itself on, for the cross-plugin export call.

    Override with FAIRDB_INTERNAL_URL when Flask is not on 127.0.0.1:5000.
    """
    return kernel_env.get("FAIRDB_INTERNAL_URL", "http://127.0.0.1:5000").rstrip("/")


# ── UI ─────────────────────────────────────────────────────────────────────────

@routes.route("/ui", methods=["GET"])
@login_required()
def federated_ui():
    tasks = []
    try:
        with g.db.cursor() as cur:
            where, params = fl_db.visible_filter(cur, g.role, g.user)
            cur.execute(
                "SELECT id, status, rounds_total, rounds_done, algorithm, "
                "dp_epsilon, simulation FROM _fd.fl_tasks WHERE " + where + " ORDER BY created_at DESC LIMIT 20", params
            )
            cols = [d[0] for d in cur.description]
            tasks = [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception:
        g.db.rollback()
    return render_template(
        "horizontal_fl/federated_learning.html",
        tasks=tasks,
        user_email=session.get("email"),
        current_path=request.path,
        vfl_available="vertical_fl_routes" in current_app.blueprints,
    )


# ── Task endpoints ─────────────────────────────────────────────────────────────

def _arch_problem(arch):
    """A fixed sentence when ``model_arch`` would size the simulation beyond sane bounds, for EVERY role (the tester caps come first
    and say more): at most 8 hidden layers of at most 1,024 units, an input of at most 5,000 and an output of at most 1,000.
    Only whole numbers are bounded here; other shapes keep the behaviour they always had (a curator is not refused for them)."""
    if not isinstance(arch, dict):
        return None
    big = lambda v, hi: isinstance(v, int) and not isinstance(v, bool) and v > hi
    dims = arch.get("hidden_dims")
    if isinstance(dims, list) and (len(dims) > 8 or any(big(d, 1024) for d in dims)):
        return "hidden_dims may have at most 8 layers of at most 1024 units."
    for key, bound in (("input_dim", 5000), ("output_dim", 1000)):
        if big(arch.get(key), bound):
            return f"{key} may be at most {bound}."
    return None


@routes.route("/tasks", methods=["POST"])
@login_required("admin", "curator", "tester")
def create_task():
    payload = request.get_json(silent=True) or {}
    required = {"dp_epsilon", "rounds_total"}
    missing = required - set(payload)
    if missing:
        return jsonify({"error": f"Missing fields: {sorted(missing)}"}), 400

    try:
        dp_epsilon = float(payload["dp_epsilon"])
        dp_delta = float(payload.get("dp_delta", 1e-5))
        rounds_total = int(payload["rounds_total"])
        sim_n_clients = int(payload.get("sim_n_clients", 5))
    except (TypeError, ValueError, OverflowError):
        return jsonify({"error": "dp_epsilon, dp_delta, rounds_total and sim_n_clients "
                                 "must be numbers"}), 400
    model_arch = payload.get("model_arch", {})
    cap_error = (
        tester_cap_error(g.role, rounds=rounds_total, clients=sim_n_clients)
        or tester_arch_error(g.role, model_arch)
        or _arch_problem(model_arch)
        or tester_task_limit_error(g.role, g.db, g.user)
    )
    if cap_error:
        return jsonify({"error": cap_error}), 400

    # Whitelist the algorithm: it is persisted and later rendered in the FL
    # dashboard. Rejecting unknown values here keeps untrusted strings out of
    # the task table (defense against stored XSS / bad engine dispatch).
    algorithm = payload.get("algorithm", "fedprox")
    allowed_algorithms = {"fedprox", "fedavg"}
    if algorithm not in allowed_algorithms:
        return (
            jsonify(
                {"error": f"Invalid algorithm; allowed: {sorted(allowed_algorithms)}"}
            ),
            400,
        )

    # A task spends the privacy budget of the dataset it is bound to, so the
    # caller must own that dataset (or be admin).
    dataset_id = payload.get("dataset_id")
    if dataset_id is not None:
        try:
            with g.db.cursor() as cur:
                assert_can_modify_dataset(cur, dataset_id, g.user, g.role)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except PermissionError:
            return jsonify({"error": "dataset not found"}), 404

    # The server adds the noise to the SUM of the clients' clipped updates and sees them un-noised, and replacing one patient moves
    # a client's update by up to 2C: the multiplier on C is twice the plain Gaussian's (see dp_round).
    noise_mult = dp_round.central_noise_multiplier(dp_epsilon, dp_delta, rounds_total)

    task_id = fl_db.create_task(
        g.db,
        algorithm=algorithm,
        rounds_total=rounds_total,
        mu=float(payload.get("mu", 0.01)),
        dp_epsilon=dp_epsilon,
        dp_delta=dp_delta,
        dp_noise_mult=noise_mult,
        dp_clip_norm=float(payload.get("dp_clip_norm", 1.0)),
        simulation=bool(payload.get("simulation", False)),
        sim_alpha=float(payload.get("sim_alpha", 0.5)),
        sim_n_clients=sim_n_clients,
        model_arch=model_arch,
        created_by=g.user,
        # Bound at creation; submit_gradients reads it from the task, never
        # from the per-request payload (closes the budget-bypass vector).
        dataset_id=dataset_id,
    )
    return jsonify({"task_id": task_id, "dp_noise_mult": noise_mult}), 201


@routes.route("/tasks", methods=["GET"])
@login_required("admin", "curator", "accessor", "visualizer", "tester")
def list_tasks():
    """Return all FL tasks as JSON (used by the UI to refresh the tasks table)."""
    try:
        with g.db.cursor() as cur:
            # Own tasks only; an admin also sees the legacy tasks without a dataset (consistent with _load_task_authorized).
            where, params = fl_db.visible_filter(cur, g.role, g.user)
            cur.execute(
                "SELECT id, status, algorithm, rounds_total, rounds_done, dp_epsilon, simulation, created_at FROM _fd.fl_tasks "
                "WHERE " + where + " ORDER BY created_at DESC LIMIT 50", params
            )
            cols = [d[0] for d in cur.description]
            tasks = [dict(zip(cols, r)) for r in cur.fetchall()]
        for t in tasks:
            if t.get("created_at"):
                t["created_at"] = str(t["created_at"])
        return jsonify(tasks), 200
    except Exception:
        g.db.rollback()
        _log.exception("listing FL tasks failed")
        return jsonify({"error": "could not list tasks"}), 500


@routes.route("/tasks/<task_id>", methods=["GET"])
@login_required("admin", "curator", "accessor", "visualizer", "tester")
def get_task(task_id):
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err
    return jsonify(task), 200


@routes.route("/tasks/<task_id>/cancel", methods=["POST"])
@login_required("admin", "curator", "tester")
def cancel_task(task_id):
    """Mark a stuck or unwanted task as cancelled (status → failed)."""
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err
    if task.get("status") == "completed":
        return jsonify({"error": "Cannot cancel a completed task"}), 400
    fl_db.set_task_status(g.db, task_id, "failed")
    return jsonify({"task_id": task_id, "status": "failed"}), 200


@routes.route("/tasks/<task_id>/export", methods=["GET"])
@login_required("admin", "curator", "accessor", "visualizer", "tester")
def export_task(task_id):
    """
    Export FL task results as JSON: task config + per-round epsilon log.
    Weights are excluded (privacy hygiene — use export-params to store them).
    """
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err

    rounds = fl_db.list_rounds(g.db, task_id)
    for r in rounds:
        r.pop("aggregated_weights", None)  # never expose raw weights

    fmt = request.args.get("format", "json")
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["round_n", "status", "client_count", "epsilon_spent", "loss", "created_at"])
        for r in rounds:
            writer.writerow([
                r.get("round_n"), r.get("status"), r.get("client_count"),
                r.get("epsilon_spent"), r.get("loss"), r.get("created_at"),
            ])
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename=fl_task_{task_id[:8]}_rounds.csv"},
        )

    # JSON export
    export = {
        "task_id": task_id,
        "algorithm": task.get("algorithm"),
        "rounds_total": task.get("rounds_total"),
        "rounds_done": task.get("rounds_done"),
        "dp_epsilon": task.get("dp_epsilon"),
        "dp_delta": task.get("dp_delta"),
        "dp_noise_mult": task.get("dp_noise_mult"),
        "dp_clip_norm": task.get("dp_clip_norm"),
        "mu": task.get("mu"),
        "simulation": task.get("simulation"),
        "sim_alpha": task.get("sim_alpha"),
        "sim_n_clients": task.get("sim_n_clients"),
        "model_arch": task.get("model_arch"),
        "status": task.get("status"),
        "created_at": str(task.get("created_at", "")),
        "rounds": [
            {
                "round_n": r.get("round_n"),
                "status": r.get("status"),
                "client_count": r.get("client_count"),
                "epsilon_spent": r.get("epsilon_spent"),
                "loss": r.get("loss"),
                "created_at": str(r.get("created_at", "")),
            }
            for r in rounds
        ],
    }
    return Response(
        json.dumps(export, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename=fl_task_{task_id[:8]}.json"},
    )


@routes.route("/tasks/<task_id>/rounds", methods=["GET"])
@login_required("admin", "curator", "accessor", "visualizer", "tester")
def list_rounds(task_id):
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err
    rounds = fl_db.list_rounds(g.db, task_id)
    # Strip raw weights from response — never expose to clients
    for r in rounds:
        r.pop("aggregated_weights", None)
    return jsonify(rounds), 200


@routes.route("/tasks/<task_id>/rounds/<int:round_n>/gradients", methods=["POST"])
@login_required("admin", "curator")
def submit_gradients(task_id, round_n):
    """
    Accept an encrypted client weight update, decrypt in memory,
    clip to L2 norm, add Gaussian DP noise, and aggregate.
    """
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err

    payload = request.get_json(silent=True) or {}
    if "ciphertext" not in payload or "nonce" not in payload:
        return jsonify({"error": "Encrypted gradient payload required"}), 400

    # Epsilon budget is keyed to the dataset bound to the task at creation
    # time — NOT the client-supplied payload — so a client cannot skip
    # budget enforcement by omitting/altering dataset_id.
    dataset_id = task.get("dataset_id")
    if dataset_id:
        # Every budget in the chain of versions of the dataset counts, and no enrolled budget at all means NOT allowed
        # (the legacy rule "no row means allowed" was for tasks without a dataset).
        with g.db.cursor() as cur:
            chain = kgdpr.lineage_budgets(cur, dataset_id, task.get("created_by"))
        if not chain:
            return jsonify({"error": "No privacy budget is set for this dataset"}), 403
        if any(b["remaining"] <= 0 for b in chain):
            return jsonify({"error": "Epsilon budget exhausted for this dataset"}), 403

    # Bind this submission to a distinct client for real-FL tasks: a client
    # may contribute at most once per round, so a single caller cannot satisfy
    # the round's client count by itself. Simulation tasks (one caller drives
    # all synthetic clients) are exempt.
    is_sim = bool(task.get("simulation"))
    if not is_sim:
        client_key = str(payload.get("site_id") or f"user:{g.user}")
        if not fl_db.register_round_submission(
            g.db, task_id, round_n, client_key
        ):
            return (
                jsonify(
                    {"error": "This client already submitted for this round"}
                ),
                409,
            )

    # Decrypt in memory — never written to disk. kernel.crypto resolves the
    # app SECRET_KEY internally; the plugin never handles the core secret.
    weights = decrypt_weights(payload, task_id)

    # DP pipeline: clip per client now; noise is added ONCE to the aggregated
    # sum below (standard DP-FedAvg). Adding noise per client and averaging
    # would shrink effective noise to ~sigma/sqrt(N), making the real epsilon
    # larger than what the RDP accountant (one GaussianDpEvent/round) reports.
    clip_norm = float(task["dp_clip_norm"])
    noise_mult = float(task["dp_noise_mult"])
    clipped = clip_gradients(weights, clip_norm)

    # Open or get current round
    rnd = fl_db.get_round(g.db, task_id, round_n)
    if rnd is None:
        fl_db.create_round(g.db, task_id, round_n)

    # Accumulate into round — fetch existing aggregated weights if present
    rnd = fl_db.get_round(g.db, task_id, round_n)
    existing = rnd.get("aggregated_weights") or []
    existing_count = rnd.get("client_count", 0)

    # Running sum of CLIPPED (un-noised) updates; noised on aggregation trigger
    if existing:
        acc = np.array(existing, dtype=np.float32) + clipped
    else:
        acc = clipped.copy()
    # For real FL the round size is the number of DISTINCT clients that have
    # registered a submission; simulation keeps the simple running counter.
    if is_sim:
        new_count = existing_count + 1
    else:
        new_count = fl_db.count_round_submissions(g.db, task_id, round_n)

    # Check if all expected clients have submitted
    clients_needed = int(task.get("sim_n_clients", 1))
    is_final = new_count >= clients_needed

    if is_final:
        # Add Gaussian noise ONCE to the accumulated sum (sensitivity = clip_norm
        # w.r.t. one client), then divide by client count to get the private
        # mean. This matches the accountant's one-Gaussian-per-round model.
        noised_sum = add_gaussian_noise_dp(acc, noise_mult, clip_norm)
        aggregated = np.nan_to_num(
            noised_sum / new_count, nan=0.0, posinf=0.0, neginf=0.0
        ).tolist()
        # The composed epsilon for replacing one patient (sensitivity 2C, see dp_round) and what THIS round adds to it. The earlier
        # code charged the cumulative value every round, which is about 6.8 times the epsilon of a 10-round run.
        dp_delta = float(task["dp_delta"])
        eps_spent = dp_round.central_epsilon_after(noise_mult, dp_delta, int(task["rounds_done"]) + 1)
        eps_round = dp_round.central_epsilon_increment(noise_mult, dp_delta, int(task["rounds_done"]) + 1)

        # Charge every budget in the dataset's chain, atomically and BEFORE persisting the round: all or none. The
        # transaction is committed together with the round by store_aggregated_weights.
        if dataset_id:
            with g.db.cursor() as cur:
                charged = kgdpr.charge_budgets(cur, dataset_id, task.get("created_by"), eps_round)
            if not charged:
                g.db.rollback()
                return (
                    jsonify({"error": "Epsilon budget exhausted for this dataset"}),
                    403,
                )

        fl_db.store_aggregated_weights(g.db, task_id, round_n,
                                        aggregated, eps_spent, None)
        fl_db.advance_task_round(g.db, task_id)

        if int(task["rounds_done"]) + 1 >= int(task["rounds_total"]):
            fl_db.set_task_status(g.db, task_id, "completed")
    else:
        # Store intermediate accumulation back into round
        with g.db.cursor() as cur:
            cur.execute(
                "UPDATE _fd.fl_rounds SET aggregated_weights=%s, client_count=%s WHERE task_id=%s AND round_n=%s",
                (json.dumps(acc.tolist()), new_count, task_id, round_n),
            )
        g.db.commit()

    return jsonify({"status": "accepted", "round": round_n, "clients": new_count,
                    "privacy_note": "Central noise: the server sees every client's un-noised clipped update, so the epsilon holds only "
                                    "if the server is trusted. It is the epsilon for replacing one patient (sensitivity 2C)."}), 200


@routes.route("/tasks/<task_id>/model", methods=["GET"])
@login_required("admin", "curator", "accessor", "visualizer", "tester")
def get_model(task_id):
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err
    weights = fl_db.get_latest_weights(g.db, task_id)
    if weights is None:
        return jsonify({"error": "No completed round yet"}), 404
    return jsonify({"task_id": task_id, "weights": weights}), 200


@routes.route("/tasks/<task_id>/simulate", methods=["POST"])
@login_required("admin", "curator", "tester")
def run_simulation(task_id):
    """
    Execute all FL rounds in-process for simulation tasks.

    Scientifically correct DP-FL protocol (McMahan et al. 2018):
      1. Each client trains locally → produces updated weights w_i
      2. Compute weight DELTA: Δ_i = w_i - w_global  (not w_i itself)
      3. Clip the DELTA to L2 norm C:  Δ_clipped = Δ_i * min(1, C/||Δ_i||)
         → This bounds client sensitivity to C, making the Gaussian mechanism valid
      4. Add Gaussian noise to the clipped delta: Δ_noised = Δ_clipped + N(0, σ²I)
         where σ = noise_mult * C
      5. Aggregate noised deltas: Δ_agg = weighted_mean(Δ_noised_i)
      6. Update global model: w_global ← w_global + Δ_agg

    Dirichlet partition uses quantile-binned targets for continuous regression,
    so α correctly controls IID/non-IID degree regardless of target type.
    """
    # torch is imported lazily here (Phase 5a): only this endpoint needs the
    # engine, so the plugin's task-CRUD surface loads even without torch.
    from .dp_round import dp_aggregate
    from .engine import (
        TabularMLP,
        dirichlet_partition,
        eval_loss,
        get_flat_weights,
        local_train_fedprox,
    )

    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err
    if not task.get("simulation"):
        return jsonify({"error": "Task is not a simulation task"}), 400
    if task.get("status") in ("completed", "running"):
        return jsonify({"error": "Task already completed" if task["status"] == "completed" else "Task is already running"}), 400

    # With datasets the run uses the sites' standardised (or protected) data, the training contract and site-side DP-SGD, in a
    # background job (see train_routes.launch); only the owner may start it. Without a dataset the synthetic simulation below runs
    # as before (with the noise added once to the sum of the clipped updates).
    body = request.get_json(silent=True) or {}
    if body.get("dataset_ids") or body.get("dataset_id") is not None:
        if str(task.get("created_by")) != str(g.user):
            return jsonify({"error": "Forbidden"}), 403
        from . import train_routes
        try:
            settings = train_routes._settings({"rounds": task["rounds_total"], "epsilon": task["dp_epsilon"]}, g.role)
            with g.db.cursor() as cur:
                return train_routes.launch(cur, g.user, body, settings, task=task)
        except Exception as exc:  # noqa: BLE001
            return train_routes._problem_reply(exc) or train_routes._generic(exc, "starting a run")

    arch       = task.get("model_arch") or {}
    input_dim  = int(arch.get("input_dim", 10))
    hidden     = arch.get("hidden_dims", [64, 32])
    output_dim = int(arch.get("output_dim", 1))
    ml_task    = arch.get("task", "regression")

    n_clients  = int(task.get("sim_n_clients", 5))
    alpha      = float(task.get("sim_alpha", 0.5))
    rounds     = int(task.get("rounds_total", 10))
    mu         = float(task.get("mu", 0.01))
    clip_norm  = float(task.get("dp_clip_norm", 1.0))
    noise_mult = float(task.get("dp_noise_mult") or 1.0)
    dp_delta   = float(task.get("dp_delta", 1e-5))

    # Synthetic dataset — large enough for signal to compete with DP noise.
    rng = np.random.default_rng(42)
    n_samples = max(n_clients * 300, 1500)
    X = rng.standard_normal((n_samples, input_dim)).astype(np.float32)
    true_w = rng.standard_normal(input_dim).astype(np.float32)
    if ml_task == "regression":
        y = (X @ true_w).astype(np.float32)
    else:
        y = rng.integers(0, max(output_dim, 2), n_samples).astype(np.float32)

    # Hold out 20% for validation loss (global convergence monitor)
    n_val = max(int(n_samples * 0.2), 50)
    X_val, y_val = X[:n_val], y[:n_val]
    X_train, y_train = X[n_val:], y[n_val:]

    # Dirichlet partition on training set (quantile-bins continuous y)
    partitions = dirichlet_partition(X_train, y_train, n_clients=n_clients, alpha=alpha)

    n_params = sum(
        np.prod(list(p.shape))
        for p in TabularMLP(input_dim, hidden, output_dim, ml_task).parameters()
    )
    sigma = noise_mult * clip_norm
    n_sites = sum(1 for px, _ in partitions if len(px))
    snr_note = (
        f"Noise multiplier z={noise_mult:.3f}, clip norm C={clip_norm:g}, {n_params} weights, {n_sites} sites. Noise is added once "
        f"to the sum of the clipped updates (std z*C={sigma:.3g}), so the mean update has noise of std z*C/{n_sites}="
        f"{sigma / max(n_sites, 1):.3g} on every weight; no update can be larger than C={clip_norm:g}. The server sees every site's "
        f"un-noised clipped update here: the epsilon assumes a trusted server."
    )

    model = TabularMLP(input_dim=input_dim, hidden_dims=hidden,
                       output_dim=output_dim, task=ml_task)
    global_weights = get_flat_weights(model)

    fl_db.set_task_status(g.db, task_id, "running")

    round_results = []
    for rnd in range(1, rounds + 1):
        fl_db.create_round(g.db, task_id, rnd)

        client_deltas = []
        for (px, py) in partitions:
            if len(px) == 0:
                continue
            local_w, _ = local_train_fedprox(
                model, global_weights, px, py,
                epochs=5, lr=0.01, mu=mu, task=ml_task
            )
            client_deltas.append(local_w - global_weights)

        # DP-FL: clip every site's WEIGHT DELTA, sum, add the Gaussian noise ONCE to the sum, divide by the number of sites
        # (equal weights). This is the mechanism the accountant models; noising each site separately was not.
        agg_delta, _stats = dp_aggregate(client_deltas, clip_norm, noise_mult)
        global_weights = global_weights + agg_delta

        # Detect divergence — NaN/Inf means noise overwhelmed signal entirely
        if np.any(np.isnan(global_weights)) or np.any(np.isinf(global_weights)):
            fl_db.set_task_status(g.db, task_id, "failed")
            return jsonify({
                "error": (
                    f"Model diverged at round {rnd}. "
                    f"Noise multiplier {noise_mult:.2f} too large for this "
                    f"ε/data combination. Increase ε or add more data."
                ),
                "snr_diagnostic": snr_note,
            }), 422

        # Compute validation loss on held-out set (global convergence monitor)
        val_loss = eval_loss(model, global_weights, X_val, y_val, task=ml_task)

        eps_spent = dp_round.central_epsilon_after(noise_mult, dp_delta, rnd)
        # the synthetic simulation is bound to no dataset, so nothing is charged; ``epsilon_spent`` is the composed replace-one epsilon

        fl_db.store_aggregated_weights(
            g.db, task_id, rnd,
            global_weights.tolist(), eps_spent, val_loss
        )
        fl_db.advance_task_round(g.db, task_id)
        round_results.append({
            "round": rnd,
            "epsilon_spent": eps_spent,
            "val_loss": val_loss,
        })

    fl_db.set_task_status(g.db, task_id, "completed")

    total_eps = round_results[-1]["epsilon_spent"] if round_results else 0.0
    return jsonify({
        "task_id": task_id,
        "rounds_completed": rounds,
        "epsilon_spent": total_eps,
        "status": "completed",
        "snr_diagnostic": snr_note,
        "privacy": {"epsilon": total_eps, "delta": dp_delta, "noise_multiplier": noise_mult, "clip_norm": clip_norm,
                    "sites": n_sites, "sigma_mean": sigma / max(n_sites, 1), "sensitivity": "2C: replacing one patient",
                    "aggregator_sees_unnoised_updates": True},
        "rounds": round_results,
    }), 200


@routes.route("/tasks/<task_id>/export-params", methods=["POST"])
@login_required("admin", "curator")
def export_params(task_id):
    """Export final aggregated FL weights as a named PBPK parameter set.

    Cross-plugin hand-off: posts to the PBPK plugin's HTTP API rather than
    importing it (guide §3). The caller's session cookie is forwarded so
    PBPK's own @login_required + ownership checks apply to the write.
    """
    task, _authz_err = _load_task_authorized(task_id)
    if _authz_err:
        return _authz_err
    weights = fl_db.get_latest_weights(g.db, task_id)
    if weights is None:
        return jsonify({"error": "No model to export yet"}), 404

    payload = request.get_json(silent=True) or {}
    name = payload.get("name", f"FL-task-{task_id[:8]}")
    description = payload.get(
        "description", f"Federated learning aggregated weights (task {task_id})"
    )

    try:
        # Fixed server-side base URL, not request.host_url: the Host header is
        # client-controlled, and this call forwards the caller's session
        # cookies to whatever host the URL names.
        resp = requests.post(
            _internal_base_url() + "/model/parameter-sets",
            json={
                "name": name,
                "description": description,
                "params": {"fl_weights": weights, "fl_task_id": task_id},
                "source": "federated",
            },
            cookies=request.cookies,
            timeout=30,
        )
    except requests.RequestException:
        _log.exception("parameter-set export call failed")
        return jsonify({"error": "parameter-set export failed"}), 502
    if resp.status_code != 201:
        return jsonify({
            "error": "parameter-set export rejected by PBPK plugin",
            "detail": resp.text,
        }), 502
    ps_id = resp.json().get("id")

    # Purge raw weights from DB after export (privacy hygiene)
    fl_db.purge_round_weights(g.db, task_id)

    return jsonify({"parameter_set_id": ps_id, "name": name}), 201


from . import train_routes  # noqa: E402 — registers the dataset-training routes on this blueprint

train_routes.register(routes)
