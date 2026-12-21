"""
db.py — PostgreSQL CRUD for the horizontal FL plugin (_fd.fl_* tables).

All functions accept a psycopg2 connection and operate within the caller's
transaction. The caller is responsible for commit/rollback.

NOTE: the DP epsilon-budget ledger that used to live here (get_epsilon_budget,
consume_epsilon, enroll_dataset, …) moved to ``kernel.dp_budget`` in migration
plan Phase 5 — it is consumed by core routes and writes a core table, so it is
not plugin-owned.
"""
from __future__ import annotations
import json
import uuid
from typing import Optional


def create_task(conn, *, algorithm: str, rounds_total: int, mu: float,
                dp_epsilon: float, dp_delta: float, dp_noise_mult: float,
                dp_clip_norm: float, simulation: bool, sim_alpha: float,
                sim_n_clients: int, model_arch: dict, created_by: Optional[str],
                dataset_id: Optional[str] = None) -> str:
    """Insert a new FL task and return its UUID."""
    task_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO _fd.fl_tasks
                (id, algorithm, rounds_total, mu, dp_epsilon, dp_delta,
                 dp_noise_mult, dp_clip_norm, simulation, sim_alpha,
                 sim_n_clients, model_arch, created_by, dataset_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (task_id, algorithm, rounds_total, mu, dp_epsilon, dp_delta,
             dp_noise_mult, dp_clip_norm, simulation, sim_alpha,
             sim_n_clients, json.dumps(model_arch), created_by, dataset_id),
        )
    conn.commit()
    return task_id


def get_task(conn, task_id: str) -> Optional[dict]:
    """Return task row as dict or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM _fd.fl_tasks WHERE id = %s", (task_id,))
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def set_task_noise(conn, task_id: str, noise_multiplier: float) -> None:
    """Record the largest noise multiplier of a run once the job has calibrated it (the task is created with none)."""
    with conn.cursor() as cur:
        cur.execute("UPDATE _fd.fl_tasks SET dp_noise_mult = %s WHERE id = %s", (float(noise_multiplier), task_id))
    conn.commit()


def advance_task_round(conn, task_id: str) -> None:
    """Increment rounds_done by 1."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE _fd.fl_tasks SET rounds_done = rounds_done + 1 WHERE id = %s",
            (task_id,),
        )
    conn.commit()


def set_task_status(conn, task_id: str, status: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE _fd.fl_tasks SET status = %s WHERE id = %s",
            (status, task_id),
        )
    conn.commit()


def create_round(conn, task_id: str, round_n: int) -> str:
    """Open a new round and return its UUID."""
    round_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO _fd.fl_rounds (id, task_id, round_n) VALUES (%s,%s,%s)",
            (round_id, task_id, round_n),
        )
    conn.commit()
    return round_id


def get_round(conn, task_id: str, round_n: int) -> Optional[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM _fd.fl_rounds WHERE task_id=%s AND round_n=%s",
            (task_id, round_n),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def register_round_submission(
    conn, task_id: str, round_n: int, client_key: str
) -> bool:
    """Record a client's submission for a round.

    Returns ``True`` if this is the client's first submission for the round,
    ``False`` if the client already submitted (UNIQUE conflict) — letting the
    caller reject duplicates so one client cannot inflate the round count.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO _fd.fl_round_submissions (task_id, round_n, client_key)
            VALUES (%s, %s, %s)
            ON CONFLICT (task_id, round_n, client_key) DO NOTHING
            RETURNING id
            """,
            (task_id, round_n, client_key),
        )
        inserted = cur.fetchone() is not None
    conn.commit()
    return inserted


def count_round_submissions(conn, task_id: str, round_n: int) -> int:
    """Number of distinct clients that have submitted for this round."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM _fd.fl_round_submissions "
            "WHERE task_id=%s AND round_n=%s",
            (task_id, round_n),
        )
        return int(cur.fetchone()[0])


def list_rounds(conn, task_id: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM _fd.fl_rounds WHERE task_id=%s ORDER BY round_n",
            (task_id,),
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def store_aggregated_weights(conn, task_id: str, round_n: int,
                              weights: list, epsilon_spent: float, loss: Optional[float]) -> None:
    """Store aggregated weights JSON and ε consumed into the round row."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE _fd.fl_rounds
            SET aggregated_weights = %s, epsilon_spent = %s, loss = %s, status = 'done'
            WHERE task_id = %s AND round_n = %s
            """,
            (json.dumps(weights), epsilon_spent, loss, task_id, round_n),
        )
    conn.commit()


def get_latest_weights(conn, task_id: str) -> Optional[list]:
    """Return aggregated_weights from the most recently completed round."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT aggregated_weights FROM _fd.fl_rounds
            WHERE task_id = %s AND status = 'done'
            ORDER BY round_n DESC LIMIT 1
            """,
            (task_id,),
        )
        row = cur.fetchone()
        return row[0] if row else None


def purge_round_weights(conn, task_id: str) -> None:
    """Delete raw aggregated weights after export (privacy hygiene)."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE _fd.fl_rounds SET aggregated_weights = NULL WHERE task_id = %s",
            (task_id,),
        )
    conn.commit()


def purge_user_tasks(cur, user_id) -> None:
    """Guest purge hook: the user's tasks; children cascade."""
    cur.execute("DELETE FROM _fd.fl_tasks WHERE created_by = %s", (user_id,))


# ── training runs on datasets (_fd.fl_task_runs, sql/002_runs.sql) ───────────────

def runs_ready(cur) -> bool:
    """True when the runs table exists and the app role holds SELECT, INSERT, UPDATE and DELETE on it, each right checked on
    its own and joined with AND (one call with a list of rights would mean ANY of them)."""
    check = " AND ".join(f"has_table_privilege(to_regclass(%s), '{right}')" for right in ("SELECT", "INSERT", "UPDATE", "DELETE"))
    cur.execute(f"SELECT CASE WHEN to_regclass(%s) IS NULL THEN false ELSE ({check}) END", ("_fd.fl_task_runs",) * 5)
    row = cur.fetchone()
    return bool(row and row[0])


def create_run(conn, task_id, owner_id, dataset_ids, contract, previous_task_id=None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO _fd.fl_task_runs (task_id, owner_id, dataset_ids, contract, previous_task_id) "
            "VALUES (%s, %s, %s, %s::jsonb, %s)",
            (task_id, owner_id, [int(i) for i in dataset_ids], json.dumps(contract), previous_task_id),
        )
    conn.commit()


def get_run(conn, task_id, owner_id=None):
    """The run row as a dict (``owner_id`` given: only when it is theirs), or None."""
    sql = ("SELECT task_id, owner_id, dataset_ids, contract, rounds, results, stop_reason, previous_task_id, announced_rounds, "
           "finish_announced, last_progress FROM _fd.fl_task_runs WHERE task_id = %s")
    params = [task_id]
    if owner_id is not None:
        sql += " AND owner_id = %s"
        params.append(owner_id)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        out = dict(zip([d[0] for d in cur.description], row))
    for k in ("contract", "rounds", "results"):
        if isinstance(out.get(k), str):
            out[k] = json.loads(out[k])
    return out


def append_run_round(cur, task_id, entry: dict) -> None:
    """Add one finished round to the run (the caller commits, together with the budget charge of that round)."""
    cur.execute("UPDATE _fd.fl_task_runs SET rounds = rounds || %s::jsonb, last_progress = now() WHERE task_id = %s",
                (json.dumps([entry]), task_id))


def finish_run(conn, task_id, results, stop_reason=None) -> None:
    with conn.cursor() as cur:
        cur.execute("UPDATE _fd.fl_task_runs SET results = %s::jsonb, stop_reason = %s, last_progress = now() WHERE task_id = %s",
                    (json.dumps(results) if results is not None else None, stop_reason, task_id))
    conn.commit()


def claim_announcements(conn, task_id, rounds_seen: int, finished: bool):
    """Atomically claim the rounds (and the end) not yet announced as trace events. Returns ``(first, last, claim_finish)``: the
    rounds ``first..last`` are the caller's to announce (none when ``first > last``). Two polls cannot claim the same round: the
    old counter is read under the row lock of the same statement that moves it."""
    with conn.cursor() as cur:
        cur.execute(
            "WITH old AS (SELECT announced_rounds FROM _fd.fl_task_runs WHERE task_id = %s FOR UPDATE) "
            "UPDATE _fd.fl_task_runs r SET announced_rounds = %s FROM old WHERE r.task_id = %s AND old.announced_rounds < %s "
            "RETURNING old.announced_rounds", (task_id, rounds_seen, task_id, rounds_seen))
        row = cur.fetchone()
        claim_finish = False
        if finished:
            cur.execute("UPDATE _fd.fl_task_runs SET finish_announced = true WHERE task_id = %s AND NOT finish_announced "
                        "RETURNING task_id", (task_id,))
            claim_finish = cur.fetchone() is not None
    conn.commit()
    return ((row[0] + 1, rounds_seen, claim_finish) if row else (rounds_seen + 1, rounds_seen, claim_finish))


def mark_stale(conn, task_id, seconds) -> bool:
    """A run that says it is pending or running but made no progress for ``seconds`` is marked failed (its worker died, or it never
    started). True when it was."""
    with conn.cursor() as cur:
        cur.execute("UPDATE _fd.fl_tasks SET status = 'failed' WHERE id = %s AND status IN ('pending', 'running') AND EXISTS "
                    "(SELECT 1 FROM _fd.fl_task_runs r WHERE r.task_id = %s AND r.last_progress < now() - make_interval(secs => %s)) "
                    "RETURNING id", (task_id, task_id, float(seconds)))
        stale = cur.fetchone() is not None
        if stale:
            cur.execute("UPDATE _fd.fl_task_runs SET stop_reason = COALESCE(stop_reason, 'stale') WHERE task_id = %s", (task_id,))
    conn.commit()
    return stale


def has_run(conn, task_id) -> bool:
    """True when the task has a run on datasets (a task bound to datasets: owner-only for everyone, admins included)."""
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM _fd.fl_task_runs WHERE task_id = %s", (task_id,))
        return cur.fetchone() is not None


_RUN_COLUMNS = ("task_id, owner_id, dataset_ids, contract, rounds, results, stop_reason, previous_task_id, announced_rounds, "
                "finish_announced, last_progress")


def _run_dict(cur, row):
    out = dict(zip([d[0] for d in cur.description], row))
    for k in ("contract", "rounds", "results"):
        if isinstance(out.get(k), str):
            out[k] = json.loads(out[k])
    return out


def latest_run(conn, owner_id):
    """The owner's newest run (any state) as a dict, or None: the training page opens on it and resumes following it."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {_RUN_COLUMNS} FROM _fd.fl_task_runs WHERE owner_id = %s ORDER BY created_at DESC LIMIT 1", (owner_id,))
        row = cur.fetchone()
        return _run_dict(cur, row) if row else None


def latest_completed_run(conn, owner_id, target_concept):
    """The owner's newest COMPLETED run with this target concept, or None: the default earlier run of a new one."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {_RUN_COLUMNS.replace('task_id', 'r.task_id', 1)} FROM _fd.fl_task_runs r JOIN _fd.fl_tasks t ON t.id = r.task_id "
                    "WHERE r.owner_id = %s AND t.status = 'completed' AND r.contract->'target'->>'concept' = %s "
                    "ORDER BY r.created_at DESC LIMIT 1", (owner_id, target_concept))
        row = cur.fetchone()
        return _run_dict(cur, row) if row else None


def runs_to_announce(conn, owner_id, limit=3):
    """The owner's newest runs whose rounds or end were not all announced as trace events: ``[(task dict, run dict)]``."""
    with conn.cursor() as cur:
        cur.execute("SELECT r.task_id FROM _fd.fl_task_runs r JOIN _fd.fl_tasks t ON t.id = r.task_id WHERE r.owner_id = %s AND "
                    "(r.announced_rounds < jsonb_array_length(r.rounds) OR (NOT r.finish_announced AND t.status IN "
                    "('completed', 'stopped', 'failed'))) ORDER BY r.created_at DESC LIMIT %s", (owner_id, int(limit)))
        ids = [r[0] for r in cur.fetchall()]
    return [(get_task(conn, str(i)), get_run(conn, str(i))) for i in ids]


def delete_task(conn, task_id) -> None:
    """Remove a task that never started (its run, rounds and clients go with it by cascade) so that it counts for nothing."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM _fd.fl_tasks WHERE id = %s", (task_id,))
    conn.commit()


def visible_filter(cur, role, user_id):
    """``(sql, params)`` for the WHERE of a task list: a user's own tasks; an admin also the legacy tasks that are bound to no dataset
    (tasks made from someone's datasets are their owner's alone, an admin included)."""
    if role != "admin":
        return "created_by = %s", (user_id,)
    cur.execute("SELECT to_regclass('_fd.fl_task_runs')")
    if cur.fetchone()[0]:
        return ("(created_by = %s OR (dataset_id IS NULL AND NOT EXISTS (SELECT 1 FROM _fd.fl_task_runs r WHERE r.task_id = _fd.fl_tasks.id)))",
                (user_id,))
    return "(created_by = %s OR dataset_id IS NULL)", (user_id,)
