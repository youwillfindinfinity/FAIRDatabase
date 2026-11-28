"""Promote a registered visualizer to ``tester`` when they start a demo story.

Only a visualizer (or a user without a role row) is promoted; admins, curators,
accessors and existing testers keep their role, so nobody is ever downgraded.
"""
from __future__ import annotations

import json
import logging

_log = logging.getLogger(__name__)

# Demo resource caps for testers (hosted demo; other roles are unlimited).
TESTER_MAX_ROUNDS = 50
TESTER_MAX_SIMULATED = 10
TESTER_MAX_EPSILON_BUDGET = 20.0      # two federated runs of epsilon 10 on the same sites (Act 5 and "add another site")
TESTER_MAX_TASKS = 20            # FL tasks (horizontal + vertical) one tester may own
TESTER_MAX_INPUT_DIM = 2000
TESTER_MAX_WIDTH = 512           # one hidden layer width, embed_dim or hidden_dim
TESTER_MAX_HIDDEN_LAYERS = 4
TESTER_MAX_OUTPUT_DIM = 100      # output_dim and the k of a multilabel_<k> task type
TESTER_MAX_EXPERTS = 8
TESTER_MAX_TASK_TYPES = 10       # also the cap on n_tasks
TESTER_MAX_SAMPLES = 100_000
TESTER_MAX_EPOCHS = 20
TESTER_MAX_BATCH = 10_000
TESTER_MAX_ARCH_BYTES = 65_536   # size of model_arch serialised as JSON
DEFAULT_INPUT_DIM = 14           # the vertical_fl simulation's default when input_dim is absent

# model_arch scalar knobs: key -> bound. Each must be a whole number in 1..bound.
_ARCH_SCALARS = {
    "input_dim": TESTER_MAX_INPUT_DIM,
    "output_dim": TESTER_MAX_OUTPUT_DIM,
    "embed_dim": TESTER_MAX_WIDTH,
    "hidden_dim": TESTER_MAX_WIDTH,
    "n_experts": TESTER_MAX_EXPERTS,
    "n_samples": TESTER_MAX_SAMPLES,
    "epochs": TESTER_MAX_EPOCHS,
    "local_epochs": TESTER_MAX_EPOCHS,
    "batch_size": TESTER_MAX_BATCH,
}


def _demo(msg: str) -> str:
    return f"Demo limit: {msg}"


def tester_cap_error(role, rounds=None, **simulated) -> str | None:
    """Message for the 400 reply when a tester asks for more than the demo allows.

    ``rounds`` is capped at TESTER_MAX_ROUNDS; each keyword in ``simulated`` (a count of
    simulated clients, sites or parties) at TESTER_MAX_SIMULATED. Both must be at least 1.
    None for other roles or when everything is within the limits.
    """
    if role != "tester":
        return None
    if rounds is not None:
        if rounds < 1:
            return _demo(f"a tester task needs at least 1 round (requested {rounds}).")
        if rounds > TESTER_MAX_ROUNDS:
            return _demo(f"a tester task may have at most {TESTER_MAX_ROUNDS} rounds "
                         f"(requested {rounds}).")
    for name, n in simulated.items():
        label = name.replace("_", " ")
        if n < 1:
            return _demo(f"a tester task needs at least 1 {label} (requested {n}).")
        if n > TESTER_MAX_SIMULATED:
            return _demo(f"a tester task may simulate at most {TESTER_MAX_SIMULATED} "
                         f"{label} (requested {n}).")
    return None


def _whole(value, name, bound) -> str | None:
    """Error text unless ``value`` coerces (as ``int()``) to a whole number in 1..bound."""
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        return _demo(f"{name} must be a whole number.")
    if n < 1 or n > bound:
        return _demo(f"{name} must be between 1 and {bound} (requested {n}).")
    return None


def _real_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _feature_groups_error(groups, input_dim, n_parties) -> str | None:
    if not isinstance(groups, list) or not all(isinstance(x, list) for x in groups):
        return _demo("feature_groups must be a list of lists.")
    if len(groups) > TESTER_MAX_SIMULATED:
        return _demo(f"at most {TESTER_MAX_SIMULATED} feature groups "
                     f"(requested {len(groups)}).")
    if n_parties is not None and len(groups) < n_parties:
        return _demo(f"feature_groups needs at least n_parties ({n_parties}) groups "
                     f"(given {len(groups)}).")
    total = 0
    for group in groups:
        total += len(group)
        if total > input_dim:
            return _demo(f"feature_groups may list at most input_dim ({input_dim}) "
                         "features in total.")
        for i in group:
            if not _real_int(i):
                return _demo("every feature index in feature_groups must be an integer.")
            if i < 0 or i >= input_dim:
                return _demo(f"feature indices must be between 0 and {input_dim - 1} "
                             f"(input_dim is {input_dim}); got {i}.")
    return None


def tester_arch_error(role, model_arch, n_parties=None) -> str | None:
    """Message when a tester's ``model_arch`` would size the simulation beyond the demo.

    Checks every compute-sizing field the simulations read (``input_dim``, ``hidden_dims``,
    ``output_dim``, ``embed_dim``, ``hidden_dim``, ``n_experts``) plus sample count, epoch
    and batch-size knobs, and ``feature_groups`` (integer indices below ``input_dim``, at
    most ``input_dim`` in total, and at least ``n_parties`` groups when ``n_parties`` is
    given). Fields that are absent are not checked (the simulation defaults are within
    bounds). The serialised ``model_arch`` is capped at TESTER_MAX_ARCH_BYTES. None for
    other roles.
    """
    if role != "tester":
        return None
    if not isinstance(model_arch, dict):
        return _demo("model_arch must be an object.")
    try:
        size = len(json.dumps(model_arch))
    except (TypeError, ValueError):
        return _demo("model_arch must be plain JSON.")
    if size > TESTER_MAX_ARCH_BYTES:
        return _demo(f"model_arch may be at most {TESTER_MAX_ARCH_BYTES} bytes as JSON.")
    for key, bound in _ARCH_SCALARS.items():
        if key in model_arch:
            err = _whole(model_arch[key], key, bound)
            if err:
                return err
    if "hidden_dims" in model_arch:
        dims = model_arch["hidden_dims"]
        if not isinstance(dims, list):
            return _demo("hidden_dims must be a list.")
        if len(dims) > TESTER_MAX_HIDDEN_LAYERS:
            return _demo(f"at most {TESTER_MAX_HIDDEN_LAYERS} hidden layers "
                         f"(requested {len(dims)}).")
        for d in dims:
            if not _real_int(d):      # the engine passes these to torch unconverted
                return _demo("each hidden width must be an integer.")
            err = _whole(d, "each hidden width", TESTER_MAX_WIDTH)
            if err:
                return err
    if "feature_groups" in model_arch:
        # The scalar loop above already proved input_dim, when present, coerces to an int.
        input_dim = int(model_arch.get("input_dim", DEFAULT_INPUT_DIM))
        err = _feature_groups_error(model_arch["feature_groups"], input_dim, n_parties)
        if err:
            return err
    return None


def tester_task_types_error(role, task_types, n_tasks=None) -> str | None:
    """Message when a tester asks for too many tasks or an oversized ``multilabel_<k>``.

    ``task_types`` is the already-validated non-empty list; ``n_tasks`` the (coerced)
    count the route stores. None for other roles.
    """
    if role != "tester":
        return None
    if n_tasks is not None:
        err = _whole(n_tasks, "n_tasks", TESTER_MAX_TASK_TYPES)
        if err:
            return err
    if len(task_types) > TESTER_MAX_TASK_TYPES:
        return _demo(f"a tester task may have at most {TESTER_MAX_TASK_TYPES} task types "
                     f"(requested {len(task_types)}).")
    for tt in task_types:
        if not isinstance(tt, str):
            return _demo("each task type must be a string.")
        if tt.startswith("multilabel_"):
            k = tt[len("multilabel_"):]
            err = _whole(k if k.isdigit() else None, "the k of multilabel_<k>",
                         TESTER_MAX_OUTPUT_DIM)
            if err:
                return err
    return None


def tester_task_count(db, user_id) -> int:
    """FL tasks (horizontal + vertical) created by ``user_id``."""
    total = 0
    with db.cursor() as cur:
        for table in ("_fd.fl_tasks", "_fd.vfl_tasks"):
            cur.execute("SELECT to_regclass(%s)", (table,))
            row = cur.fetchone()
            if not row or row[0] is None:       # plugin not installed: no such tasks
                continue
            cur.execute(f"SELECT count(*) FROM {table} WHERE created_by = %s",
                        (str(user_id),))
            row = cur.fetchone()
            total += int(row[0]) if row else 0
    return total


def tester_budget_error(role, total_budget) -> str | None:
    """Message when a tester enrols a dataset with a total privacy budget above the demo cap. None for other roles."""
    if role == "tester" and total_budget > TESTER_MAX_EPSILON_BUDGET:
        return _demo(f"a tester may enrol a dataset with a total_budget of at most {TESTER_MAX_EPSILON_BUDGET:g}.")
    return None


def tester_task_limit_error(role, db, user_id) -> str | None:
    """Message when a tester already owns TESTER_MAX_TASKS FL tasks. None for other roles."""
    if role != "tester":
        return None
    if tester_task_count(db, user_id) >= TESTER_MAX_TASKS:
        return _demo(f"a tester may own at most {TESTER_MAX_TASKS} federated tasks; "
                     "you have reached the limit.")
    return None


def _safe_rollback(db) -> None:
    try:
        db.rollback()
    except Exception:
        _log.warning("rollback after a failed tester promotion also failed", exc_info=True)


def is_tester_in_db(db, user_id) -> bool:
    """True when ``user_id`` already holds the ``tester`` role row. Never raises."""
    try:
        with db.cursor() as cur:
            cur.execute("SELECT role::text FROM _fd.user_roles WHERE user_id = %s", (user_id,))
            row = cur.fetchone()
        return bool(row) and row[0] == "tester"
    except Exception as exc:
        _safe_rollback(db)
        _log.warning("could not read the role of user %s: %s", user_id, exc)
        return False


def promote_to_tester(db, user_id) -> bool:
    """Give ``user_id`` the ``tester`` role if they are a visualizer; True when promoted.

    One transaction: lock the role row, upsert the role, append to ``_fd.role_audit``.
    Never raises; any failure (for example a database whose ``_fd.user_role`` enum has
    no ``tester`` value) rolls back, logs a warning and returns False.
    """
    try:
        with db.cursor() as cur:
            cur.execute(
                "SELECT role::text FROM _fd.user_roles WHERE user_id = %s FOR UPDATE",
                (user_id,),
            )
            row = cur.fetchone()
            old_role = row[0] if row else None
            if old_role not in (None, "visualizer"):
                _safe_rollback(db)
                return False
            cur.execute(
                "INSERT INTO _fd.user_roles (user_id, role, assigned_by) "
                "VALUES (%s, 'tester'::_fd.user_role, %s) "
                "ON CONFLICT (user_id) DO UPDATE "
                "SET role = 'tester'::_fd.user_role, "
                "    assigned_by = EXCLUDED.assigned_by, "
                "    assigned_at = now() "
                "WHERE _fd.user_roles.role = 'visualizer'",
                (user_id, user_id),
            )
            if cur.rowcount != 1:
                # The role changed since the lock was read; leave it alone.
                _safe_rollback(db)
                return False
            cur.execute(
                "INSERT INTO _fd.role_audit "
                "(user_id, old_role, new_role, changed_by) VALUES "
                "(%s, %s::_fd.user_role, %s::_fd.user_role, %s)",
                (user_id, old_role, "tester", user_id),
            )
        db.commit()
        return True
    except Exception as exc:
        _safe_rollback(db)
        _log.warning("could not promote user %s to tester: %s", user_id, exc)
        return False
