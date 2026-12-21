"""Live: the three PFAS hospitals and the held-back one are loaded, standardised, (one) protected, checked against the training
contract, budgeted and trained as the background job does it, then everything is removed.

Skips when the tables it needs are missing or not granted to the app role (the SQL has not been applied to this database): the
standardisation tables, the GDPR tables with ``_fd.plugin_audit``, and ``_fd.fl_task_runs``. When ``_fd.fl_epsilon_budget`` is
missing it still checks the contract and the refusal (no budget table means nothing is enrolled, which is refused) and skips only
the training. Everything is keyed to a random owner id and removed in ``finally``; nothing is left in any table.
"""
import threading
import uuid

import numpy as np
import pytest

from app import get_db
from kernel import dp_budget, fl as kfl, jobs
from plugins.horizontal_fl import db as fl_db, runner, training
from plugins.pipeline_demo.datasets import pfas
from src.datasets import purge
from src.datasets.loader import create_owned_dataset
from src.fl import sites as fsites
from src.privacy import gdpr_store as gstore
from src.standardise import headers, pipeline, store as sstore
from src.standardise.pipeline import Mapping

TARGET = "infant_shannon_12m"
BUDGET_IDS = []          # dataset ids enrolled: _fd.fl_epsilon_budget has no owner and no foreign key
OWN_DATASETS = "SELECT id FROM _fd.metadata_tables WHERE owner_id = %s"


def load_site(cur, owner, name, tables):
    site = next(s for s in pfas.build().sites if s.name == name)
    made = create_owned_dataset(cur, owner_id=owner, name="fl_live", columns=list(site.columns), rows=[list(r) for r in site.rows],
                                patient_col=site.patient_col, announce=False)
    tables.extend(made.chunk_tables)
    # the standardisation of Act 2, by its own functions (the suggested mapping; impossible values become missing)
    source = sstore.own_dataset(cur, made.dataset_id, owner)
    pid, header, patients, data = sstore.read_dataset(cur, source, owner)
    maps = [Mapping(c, sug.concept, sug.unit) for c, sug in headers.suggest_columns(header).items()]
    an = pipeline.analyse(header, data, maps)
    out = pipeline.apply(an, maps, {g.key: "missing" for g in an.groups.values()}, pid)
    std = sstore.create_version(cur, owner_id=owner, source=source, patient_col=pid, patients=patients, outcome=out)
    tables.extend(std.chunk_tables)
    return made, std


def _finished_run(db, owner, rounds=3):
    """A completed run with ``rounds`` stored rounds and nothing announced yet."""
    tid = fl_db.create_task(db, algorithm="dpsgd", rounds_total=rounds, mu=0.0, dp_epsilon=1.0, dp_delta=1e-5, dp_noise_mult=None,
                            dp_clip_norm=0.5, simulation=True, sim_alpha=0.5, sim_n_clients=2, model_arch={}, created_by=owner)
    fl_db.create_run(db, tid, owner, [1], {"target": {"concept": "x"}, "sites": []})
    with db.cursor() as cur:
        for r in range(1, rounds + 1):
            fl_db.append_run_round(cur, tid, {"round": r})
    db.commit()
    fl_db.set_task_status(db, tid, "completed")
    return tid


def _claim_together(connect, tid, rounds, n=2):
    """``n`` connections claim the same finished run at the same moment; the list of what each one got."""
    conns, got, gate = [connect() for _ in range(n)], [None] * n, threading.Barrier(n)

    def work(i):
        gate.wait()
        got[i] = fl_db.claim_announcements(conns[i], tid, rounds, True)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    [c.close() for c in conns]
    return got


def claim_race(db, connect, owner):
    """Two sessions claim one finished run: exactly one gets the rounds and the end (``claim_announcements``, ``runs_to_announce``)."""
    for _ in range(5):
        tid = _finished_run(db, owner)
        assert [r["task_id"] for _, r in fl_db.runs_to_announce(db, owner)] == [tid]
        got = _claim_together(connect, tid, 3)
        assert None not in got
        assert sum(max(0, last - first + 1) for first, last, _ in got) == 3          # every round claimed by exactly one session
        assert sum(1 for *_, fin in got if fin) == 1                                 # and the end by exactly one
        assert fl_db.runs_to_announce(db, owner) == []
        fl_db.delete_task(db, tid)
    # the lock path, deterministically: a session holds the row lock, the claimant waits, the holder moves the counter, the claimant gets nothing
    tid = _finished_run(db, owner)
    holder = connect()
    with holder.cursor() as cur:
        cur.execute("SELECT announced_rounds FROM _fd.fl_task_runs WHERE task_id = %s FOR UPDATE", (tid,))
    waiter, out = connect(), []
    t = threading.Thread(target=lambda: out.append(fl_db.claim_announcements(waiter, tid, 3, False)))
    t.start()
    t.join(1.0)
    assert t.is_alive()                                                              # blocked on the held row
    with holder.cursor() as cur:
        cur.execute("UPDATE _fd.fl_task_runs SET announced_rounds = 3 WHERE task_id = %s", (tid,))
    holder.commit()
    t.join(30)
    assert out and out[0][0] > out[0][1]                                             # nothing left for the waiter
    holder.close(), waiter.close()
    fl_db.delete_task(db, tid)


def shared_chain_total(db, owner, tables, settings):
    """Two simulated sites of ONE dataset with different numbers of patients share one chain: it ends at the largest site's cumulative
    epsilon (the increment of the running maximum is charged), not at the sum of each round's largest increment."""
    site = pfas.build().sites[3]
    with db.cursor() as cur:
        made = create_owned_dataset(cur, owner_id=owner, name="fl_live_chain", columns=list(site.columns), rows=[list(r) for r in site.rows],
                                    patient_col=site.patient_col, announce=False)
    tables.extend(made.chunk_tables)
    db.commit()
    ds = made.dataset_id
    BUDGET_IDS.append(ds)
    dp_budget.enroll_dataset(db, ds, 20.0)
    rng = np.random.default_rng(7)

    def fake(n):
        return training.SiteData(f"n{n}", rng.normal(size=(n, 7)), rng.normal(size=n), rng.normal(size=(40, 7)), rng.normal(size=40))

    data = [fake(400), fake(500)]
    plan = training.plan([400, 500], settings)
    largest = max(c[-1] for c in plan["cumulative"])
    summed = sum(max(c[r] - (c[r - 1] if r else 0.0) for c in plan["cumulative"]) for r in range(settings.rounds))
    tid = fl_db.create_task(db, algorithm="dpsgd", rounds_total=settings.rounds, mu=0.0, dp_epsilon=settings.epsilon, dp_delta=settings.delta,
                            dp_noise_mult=None, dp_clip_norm=settings.clip, simulation=True, sim_alpha=0.5, sim_n_clients=2,
                            model_arch={}, created_by=owner, dataset_id=ds)
    fl_db.create_run(db, tid, owner, [ds], {"target": {"concept": "x"}, "sites": []})
    runner.run_job(db, {"task_id": tid, "owner_id": owner, "charge_ids": [ds], "site_datasets": [ds, ds], "sites": data,
                        "settings": settings, "target_scale": 1.0})
    assert fl_db.get_task(db, tid)["status"] == "completed"
    with db.cursor() as cur:
        spent = gstore.lineage_budgets(cur, ds, owner)[0]["spent"]
    assert spent == pytest.approx(largest, rel=1e-6) and spent <= settings.epsilon + 1e-9
    assert summed >= largest - 1e-9                                                  # what the old rule would have charged (never less)


def scenario(db, owner, tables, budget_table, connect=None):
    names = ["St. Elara Hospital", "Ridgeway Medical Centre", "Harbourview Clinic"]
    loaded = []
    with db.cursor() as cur:
        for n in names:
            loaded.append(load_site(cur, owner, n, tables))
        made_h, std_h = loaded[2]
        # a protected copy of the third site: no names, no postcode, every row kept (the plan itself is Act 4's business)
        _, header, patients, rows = gstore.read(cur, gstore.own_dataset(cur, std_h.dataset_id, owner), owner)
        keep_cols = [c for c in header if c not in ("person_name", "postcode")]
        idx = [header.index(c) for c in keep_cols]
        prot = gstore.create_protected(
            cur, owner_id=owner, source=gstore.own_dataset(cur, std_h.dataset_id, owner), patient_col="pat_no", header=keep_cols,
            rows=[[r[i] for i in idx] for r in rows], patients=patients, keep=[True] * len(rows), plan=[], dropped=["person_name", "postcode"],
            k_target=5, k_achieved=5, classes=1, p29_before=None, p29_after=None)
        tables.extend(prot.chunk_tables)
    db.commit()
    ids = [made.dataset_id for made, _ in loaded]

    with db.cursor() as cur:
        # the contract: the originals are read through their standardised copies, the third through its protected copy
        contract, sites = kfl.prepare(cur, ids, owner, TARGET)
        assert all(len(x["train"]) + len(x["test"]) == 400 and len(x["test"]) == 80 for x in sites)
        assert [s["kind"] for s in sites] == ["standardised", "standardised", "protected"]
        assert sites[2]["dataset_id"] == prot.dataset_id and sites[2]["std_id"] == loaded[2][1].dataset_id
        assert contract["input_dim"] == 7 and [s["status"] for s in contract["sites"]] == ["ok", "ok", "ok"]
        assert {x["concept"] for x in contract["left_out"]} == {"person_name", "postcode"}
        # another user sees nothing of it
        with pytest.raises(kfl.SiteProblem, match="not found"):
            kfl.prepare(cur, ids, str(uuid.uuid4()), TARGET)
        # the fourth hospital is not standardised yet: the tip, with the id to standardise
        extra = create_owned_dataset(cur, owner_id=owner, name="fl_live_ng", columns=list(pfas.build().sites[3].columns),
                                     rows=[list(r) for r in pfas.build().sites[3].rows], patient_col=pfas.build().sites[3].patient_col, announce=False)
        tables.extend(extra.chunk_tables)
        with pytest.raises(kfl.NotStandardised) as e:
            kfl.prepare(cur, ids + [extra.dataset_id], owner, TARGET)
        assert e.value.dataset_id == extra.dataset_id and "Standardise" in str(e.value)
        charge_ids = [s["dataset_id"] for s in sites]
        assert kfl.problems(cur, charge_ids, owner, 1.0)[0].endswith(kfl.NO_BUDGET)          # nothing enrolled: not allowed
        assert not kfl.charge_round(cur, charge_ids, owner, 0.1)
    db.rollback()
    if connect is not None:
        claim_race(db, connect, owner)
    if not budget_table:
        return

    # budgets: the standardised version of each site (the third site's chain holds the protected copy too)
    std_ids = [std.dataset_id for _, std in loaded]
    BUDGET_IDS.extend(std_ids)
    for ds in std_ids:
        dp_budget.enroll_dataset(db, ds, 20.0)
    settings = training.Settings()
    contract_rows = {s["dataset_id"]: s for s in sites}
    data = []
    for st in sites:
        X, y, _ = kfl.encode_site(contract, st["header"], st["train"])
        Xt, yt, _ = kfl.encode_site(contract, st["header"], st["test"])
        data.append(training.SiteData(st["label"], X, y, Xt, yt))
    plan = training.plan([len(d.y) for d in data], settings)         # what the job will calibrate: every hospital pays the epsilon chosen
    per_site = [cum[-1] for cum in plan["cumulative"]]
    assert all(settings.epsilon - 1e-3 <= e <= settings.epsilon for e in per_site)
    with db.cursor() as cur:
        assert kfl.problems(cur, charge_ids, owner, settings.epsilon) == []
    task_id = fl_db.create_task(db, algorithm="dpsgd", rounds_total=settings.rounds, mu=0.0, dp_epsilon=settings.epsilon, dp_delta=settings.delta,
                                dp_noise_mult=None, dp_clip_norm=settings.clip, simulation=True, sim_alpha=0.5, sim_n_clients=3,
                                model_arch={"input_dim": 7, "contract": kfl.drawer_json(contract)}, created_by=owner, dataset_id=charge_ids[0])
    fl_db.create_run(db, task_id, owner, charge_ids, contract)
    spec = {"task_id": task_id, "owner_id": owner, "charge_ids": charge_ids, "site_datasets": charge_ids, "sites": data, "settings": settings,
            "target_scale": contract["target"]["std"]}
    runner.run_job(db, spec)
    run = fl_db.get_run(db, task_id, owner)
    assert fl_db.get_task(db, task_id)["status"] == "completed" and len(run["rounds"]) == settings.rounds and run["stop_reason"] is None
    assert run["results"]["final"]["pooled"]["r2"] > 0.05 and "weights" not in run["results"]
    assert fl_db.get_task(db, task_id)["dp_noise_mult"] == pytest.approx(max(plan["zs"]))            # recorded by the job after calibrating
    assert fl_db.get_run(db, task_id, str(uuid.uuid4())) is None                               # another owner reads nothing
    assert fl_db.latest_completed_run(db, owner, TARGET)["task_id"] == task_id
    with db.cursor() as cur:
        for ds, want in zip(std_ids, per_site):    # every site's chain was charged its OWN increments: they add up to its own converted epsilon
            assert kfl.problems(cur, [ds], owner, 21.0)                                         # and it shows in what is left
            chain = gstore.lineage_budgets(cur, ds, owner)
            assert chain[0]["spent"] == pytest.approx(want, rel=1e-6) and want <= settings.epsilon + 1e-9
        cur.execute("SELECT count(*) FROM _fd.fl_rounds WHERE task_id = %s", (task_id,))
        assert cur.fetchone()[0] == settings.rounds
    spent = per_site

    # a budget that runs out stops the run: what is left holds the first two rounds of the next run and not the third
    first = [c[1] for c in plan["cumulative"]]                                       # cumulative epsilon after round 2
    for ds, sp, two in zip(std_ids, spent, first):
        dp_budget.enroll_dataset(db, ds, sp + two + 0.01)
    task2 = fl_db.create_task(db, algorithm="dpsgd", rounds_total=settings.rounds, mu=0.0, dp_epsilon=settings.epsilon, dp_delta=settings.delta,
                              dp_noise_mult=None, dp_clip_norm=settings.clip, simulation=True, sim_alpha=0.5, sim_n_clients=3,
                              model_arch={}, created_by=owner, dataset_id=charge_ids[0])
    fl_db.create_run(db, task2, owner, charge_ids, contract, previous_task_id=task_id)
    runner.run_job(db, dict(spec, task_id=task2))
    run2 = fl_db.get_run(db, task2, owner)
    assert fl_db.get_task(db, task2)["status"] == "stopped" and run2["stop_reason"] == "budget" and len(run2["rounds"]) == 2
    with db.cursor() as cur:
        for ds in std_ids:
            chain = gstore.lineage_budgets(cur, ds, owner)
            assert chain[0]["spent"] <= chain[0]["total"] + 1e-9                           # never overshoots
    fl_db.claim_announcements(db, task2, len(run2["rounds"]), True)
    assert fl_db.get_run(db, task2, owner)["announced_rounds"] == len(run2["rounds"])
    assert fl_db.claim_announcements(db, task2, len(run2["rounds"]), True)[0] > len(run2["rounds"])   # claimed once
    shared_chain_total(db, owner, tables, settings)
    with db.cursor() as cur:
        assert purge.drop_datasets(cur, owner, [m.table_name for m, _ in loaded]) >= 3
    db.commit()


def test_federated_training_on_the_pfas_sites_end_to_end_and_clean_up(app):
    owner, tables = str(uuid.uuid4()), []
    with app.app_context():
        db = get_db()
        with db.cursor() as cur:
            if not (sstore.tables_ready(cur) and gstore.tables_ready(cur) and fl_db.runs_ready(cur)):
                pytest.skip("the standardisation, GDPR, audit or training-run tables do not exist or are not granted here")
            cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
            budget_table = bool(cur.fetchone()[0])
        try:
            scenario(db, owner, tables, budget_table, connect=jobs._connect)
        finally:
            db.rollback()
            with db.cursor() as cur:
                cur.execute("DELETE FROM _fd.fl_tasks WHERE created_by = %s", (owner,))                      # runs and rounds cascade
                for t in tables:
                    cur.execute(f'DROP TABLE IF EXISTS _fd."{t}"')
                cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
                if cur.fetchone()[0]:
                    cur.execute(f"DELETE FROM _fd.fl_epsilon_budget WHERE dataset_id IN ({OWN_DATASETS})", (owner,))
                    if BUDGET_IDS:
                        cur.execute("DELETE FROM _fd.fl_epsilon_budget WHERE dataset_id = ANY(%s)", (list(BUDGET_IDS),))
                cur.execute("DELETE FROM _fd.metadata_tables WHERE owner_id = %s", (owner,))
            db.commit()
        with db.cursor() as cur:
            for table, col in (("_fd.fl_tasks", "created_by"), ("_fd.fl_task_runs", "owner_id"), ("_fd.dataset_versions", "owner_id"),
                               ("_fd.std_mappings", "owner_id"), ("_fd.std_reports", "owner_id"), ("_fd.gdpr_protections", "owner_id"),
                               ("_fd.metadata_tables", "owner_id")):
                cur.execute(f"SELECT count(*) FROM {table} WHERE {col} = %s", (owner,))
                assert cur.fetchone()[0] == 0, table
            cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
            if cur.fetchone()[0] and BUDGET_IDS:
                cur.execute("SELECT count(*) FROM _fd.fl_epsilon_budget WHERE dataset_id = ANY(%s)", (list(BUDGET_IDS),))
                assert cur.fetchone()[0] == 0
        BUDGET_IDS.clear()
