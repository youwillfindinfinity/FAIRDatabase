"""The background job of a training run on datasets: charge the budgets, write each round, save the results.

It runs on its own connection (``kernel.jobs``). A round is one transaction: the privacy budget of EVERY site's chain is charged
(``kernel.fl.charge_round``, atomic per chain) BEFORE the noisy aggregate is kept, then the round row, the run's round list and the
task's counter are written, then it commits. A refused charge rolls the transaction back (the charges already made on earlier
sites with it) and ends the run as ``stopped``. Nothing here holds a data value: counts, epsilons and scores.
"""
from __future__ import annotations

import json
import logging
import uuid

from kernel import fl as kfl

from . import db as fl_db, dpsgd, training

__all__ = ["run_job"]
_log = logging.getLogger(__name__)


def _store_round(cur, task_id, entry, weights):
    cur.execute("INSERT INTO _fd.fl_rounds (id, task_id, round_n, status, client_count, epsilon_spent, aggregated_weights, loss) "
                "VALUES (%s, %s, %s, 'done', %s, %s, %s, %s)",
                (str(uuid.uuid4()), task_id, entry["round"], entry["sites"], entry["epsilon_total"], json.dumps(weights), entry.get("loss")))
    cur.execute("UPDATE _fd.fl_tasks SET rounds_done = rounds_done + 1 WHERE id = %s", (task_id,))
    fl_db.append_run_round(cur, task_id, entry)


def run_job(db, spec):
    """``spec``: task_id, owner_id, charge_ids (the dataset version of each distinct dataset), site_datasets (the dataset id of every
    site, in order: simulated sites of one dataset share one chain, which pays the increment of the largest site's cumulative epsilon), sites
    (``training.SiteData`` list), settings (``training.Settings``), target_scale. The noise of every hospital is calibrated HERE, in
    the job, from its own number of patients (``training.plan``): a calibration costs about half a second per hospital size and does
    not belong in a request. A calibration that fails ends the run as ``error`` with its fixed sentence, before any charge."""
    task_id = spec["task_id"]
    state = {"open": False, "external": False}

    def still_running():
        """False when the task was cancelled, marked stale or deleted meanwhile: the job then charges nothing more and leaves the
        status alone."""
        task = fl_db.get_task(db, task_id)
        return bool(task and task["status"] == "running")

    def chain_charges(r, cumulative):
        """What each chain pays in round ``r`` (1-based) and its total so far. Simulated sites of one dataset share a chain. They are
        disjoint parts of one dataset (parallel composition), so the chain pays the increment of the RUNNING MAXIMUM of its sites'
        cumulative epsilons: its total is then exactly the largest site's cumulative epsilon, where summing each round's largest
        increment would overshoot it (400 and 500 patients at epsilon 10 gave 10.44). If a site_column partition lets a replaced
        record move between two sites, that is a removal at one and an addition at the other, which costs at most
        eps_ar(A) + eps_ar(B) <= 2 * max eps_ar: the replace-one conversion (2 eps_ar, (1 + e^eps) delta) of the largest site covers it."""
        per, total = [], []
        for cid in spec["charge_ids"]:
            cums = [c for ds, c in zip(spec["site_datasets"], cumulative) if ds == cid]
            now = max(c[r - 1] for c in cums)
            before = max(c[r - 2] for c in cums) if r > 1 else 0.0
            per.append(now - before)
            total.append(now)
        return per, total

    def on_round(kind, e):
        if kind == "charge":
            if not still_running():
                state["external"] = True
                db.rollback()
                return False
            per, total = chain_charges(e["round"], the_plan["cumulative"])
            with db.cursor() as cur:
                ok = kfl.charge_round(cur, spec["charge_ids"], spec["owner_id"], per)
            if not ok:
                db.rollback()
                return False
            state["open"] = True                 # the charge stays in the open transaction until the round is stored
            return {"epsilon_round": max(per), "epsilon_total": max(total)}
        weights = e.pop("weights")
        with db.cursor() as cur:
            _store_round(cur, task_id, e, weights)
        db.commit()
        state["open"] = False
        return True

    the_plan = None
    try:
        fl_db.set_task_status(db, task_id, "running")
        try:
            the_plan = spec.get("plan") or training.plan([len(x.y) for x in spec["sites"]], spec["settings"])
        except dpsgd.CalibrationError as exc:                # a fixed sentence: nothing was charged, no round was written
            _log.error("calibration failed: %s", type(exc).__name__)
            fl_db.finish_run(db, task_id, {"error": str(exc)}, "error")
            fl_db.set_task_status(db, task_id, "failed")
            return
        fl_db.set_task_noise(db, task_id, max(the_plan["zs"]))
        result = training.run(spec["sites"], spec["settings"], target_scale=spec["target_scale"], on_round=on_round, plan_=the_plan)
        if state["open"]:
            db.rollback()                        # defensive: a charge whose round was not stored is given back, never kept
        if state["external"] or not still_running():
            return                               # cancelled or marked stale while running: leave its status and results alone
        result.pop("weights", None)
        reason = result["stopped"]
        fl_db.finish_run(db, task_id, {k: v for k, v in result.items() if k != "rounds"}, reason)
        fl_db.set_task_status(db, task_id, "completed" if reason is None else ("stopped" if reason == "budget" else "failed"))
    except Exception as exc:  # noqa: BLE001 — the class only: a message could hold a value
        _log.error("training run failed: %s", type(exc).__name__)
        try:
            db.rollback()
            fl_db.finish_run(db, task_id, None, "error")
            fl_db.set_task_status(db, task_id, "failed")
        except Exception:  # noqa: BLE001
            _log.error("could not record the failed run")
