"""Live: pseudonymise, measure, protect and add noise to the PFAS data against the real database, then erase it.

Skips when the GDPR or standardisation tables, or the audit table (``_fd.plugin_audit``: insert, select and delete), are
missing or not granted to the app role (the SQL has not been applied to this database). Everything is keyed to a random owner id and removed in ``finally``; nothing is left in any table.
"""
import json
import uuid

import pytest

from app import get_db
from plugins.pipeline_demo.datasets import pfas
from src.datasets import purge
from src.datasets.loader import create_owned_dataset
from src.privacy import dp, generalise, gdpr_store as gstore, pseudonym, risk
from src.standardise import headers, pipeline, store as sstore
from src.standardise.pipeline import Mapping

SITE = next(s for s in pfas.build().sites if s.name == "Harbourview Clinic")
QI = ["birth_date", "postcode", "delivery_date"]
KEY = "k" * 16 + "0123456789abcdef"
GDPR_TABLES = ("_fd.gdpr_assessments", "_fd.gdpr_protections", "_fd.gdpr_noise_runs")
BUDGET_IDS = []          # dataset ids the scenario enrolled: _fd.fl_epsilon_budget has no owner and no foreign key
OWN_DATASETS = "SELECT id FROM _fd.metadata_tables WHERE owner_id = %s"


def scenario(db, owner, tables, monkeypatch):
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    with db.cursor() as cur:
        made = create_owned_dataset(cur, owner_id=owner, name="gdpr_live", columns=list(SITE.columns),
                                    rows=[list(r) for r in SITE.rows], patient_col=SITE.patient_col, announce=False)
        tables.extend(made.chunk_tables)
        cur.execute(f'SELECT "{SITE.patient_col}" FROM _fd."{made.chunk_tables[0]}" ORDER BY rowid LIMIT 1')
        assert cur.fetchone()[0] == pseudonym.pseudonymise(SITE.rows[0][0])            # keyed, not plain SHA-256
        source = sstore.own_dataset(cur, made.dataset_id, owner)
        pid, header, patients, data = sstore.read_dataset(cur, source, owner)
        patients_before, data_before = list(patients), [list(r) for r in data]
        maps = [Mapping(c, s.concept, s.unit) for c, s in headers.suggest_columns(header).items()]
        an = pipeline.analyse(header, data, maps)
        out = pipeline.apply(an, maps, {g.key: "missing" for g in an.groups.values()}, pid)
        std = sstore.create_version(cur, owner_id=owner, source=source, patient_col=pid, patients=patients, outcome=out)
        tables.extend(std.chunk_tables)
    db.commit()

    with db.cursor() as cur:
        std_source = gstore.own_dataset(cur, std.dataset_id, owner)
        assert gstore.own_dataset(cur, std.dataset_id, str(uuid.uuid4())) is None
        patient_col, header, patients, rows = gstore.read(cur, std_source, owner)
        pos = {c: i for i, c in enumerate(header)}
        before = risk.assess(rows, [pos[c] for c in QI], 5)
        assert before.k == 1 and before.unique >= 380
        gstore.save_assessment(cur, std.dataset_id, owner, before, QI, ["infant_shannon_12m"], 0.0)
        last = gstore.last_assessment(cur, std.dataset_id, owner)
        assert last["k"] == 1 and last["histogram"] == before.histogram and last["qi"] == QI
        assert gstore.last_assessment(cur, std.dataset_id, str(uuid.uuid4())) is None

        cols = {c: [r[pos[c]] for r in rows] for c in QI}
        kinds = {c: generalise.guess_kind(c, v) for c, v in cols.items()}
        sug = generalise.suggest(cols, kinds, 5, 0.10)
        out_cols, keep, ev, normal = generalise.apply_levels(cols, kinds, sug.levels, 5)
        direct = {"person_name"}
        removed = {c for c in QI if normal[c] >= generalise.removed_level(kinds[c])}
        names = [c for c in header if c not in direct and c not in removed]
        table = [[out_cols[c][i] if c in out_cols else rows[i][pos[c]] for c in names] for i, kp in enumerate(keep) if kp]
        prot = gstore.create_protected(
            cur, owner_id=owner, source=std_source, patient_col=patient_col, header=names, rows=table, patients=patients,
            keep=keep, plan=[{"column": c, "level": int(normal[c])} for c in QI], dropped=sorted(direct | removed),
            k_target=5, k_achieved=int(ev.k), classes=ev.classes, p29_before=0.0, p29_after=None,
            sensitive=["infant_shannon_12m"])
        tables.extend(prot.chunk_tables)
    db.commit()

    with db.cursor() as cur:
        assert sstore.version_row(cur, prot.dataset_id) == (std.dataset_id, "protected")
        found = gstore.protection(cur, prot.dataset_id, owner)
        assert found["k_achieved"] >= 5 and found["rows_in"] == 400 and found["rows_suppressed"] == ev.suppressed
        assert gstore.protection(cur, prot.dataset_id, str(uuid.uuid4())) is None
        # a double click: the same plan, k and sensitive columns find the copy that exists and make no second one
        plan = [{"column": c, "level": int(normal[c])} for c in QI]
        assert gstore.existing_protection(cur, std.dataset_id, owner, plan, 5, ["infant_shannon_12m"]) == prot.dataset_id
        assert gstore.existing_protection(cur, std.dataset_id, owner, plan, 5, []) is None            # another choice: another copy
        assert gstore.existing_protection(cur, std.dataset_id, str(uuid.uuid4()), plan, 5, ["infant_shannon_12m"]) is None
        cur.execute("SELECT count(*) FROM _fd.gdpr_protections WHERE source_dataset_id = %s", (std.dataset_id,))
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT count(*) FROM _fd.dataset_versions WHERE source_dataset_id = %s AND kind = 'protected'", (std.dataset_id,))
        assert cur.fetchone()[0] == 1
        assert gstore.latest_protections(cur, owner, [std.dataset_id]) == {std.dataset_id: prot.dataset_id}
        # the protected table: the original keys exactly, no names, the plan's generalised text, and k >= 5 for real
        cur.execute(f'SELECT * FROM _fd."{prot.chunk_tables[0]}" ORDER BY rowid')
        got = cur.fetchall()
        columns = [d[0] for d in cur.description]
        assert "person_name" not in columns and len(got) == 400 - ev.suppressed
        stored_keys = [r[columns.index(patient_col)] for r in got]
        assert stored_keys == [p for p, kp in zip(patients, keep) if kp]
        qi_now = [columns.index(c) for c in QI if c in columns]
        assert risk.assess([list(r) for r in got], qi_now, 5).k >= 5
        # the original and the standardised copy are untouched
        assert sstore.read_dataset(cur, source, owner)[2:] == (patients_before, data_before)
        assert gstore.read(cur, std_source, owner)[2:] == (patients, rows)
        cur.execute(f'SELECT count(*) FROM _fd."{made.chunk_tables[0]}"')
        assert cur.fetchone()[0] == 400

        original_gone = False
        chain_checked = False
        # noise: every enrolled budget in the chain (original, standardised copy, protected copy) is charged, or none
        cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
        if cur.fetchone()[0]:
            for ds, total in ((made.dataset_id, 3.0), (std.dataset_id, 2.0)):
                BUDGET_IDS.append(ds)
                cur.execute("INSERT INTO _fd.fl_epsilon_budget (dataset_id, total_budget) VALUES (%s, %s) "
                            "ON CONFLICT (dataset_id) DO UPDATE SET total_budget = %s, spent = 0", (ds, total, total))
            db.commit()
            chain = gstore.lineage_budgets(cur, prot.dataset_id, owner)              # asked from the youngest copy
            assert [b["dataset_id"] for b in chain] == sorted([made.dataset_id, std.dataset_id])
            assert gstore.lineage_budgets(cur, made.dataset_id, owner) == chain      # and from the root: the same chain
            assert gstore.lineage_budgets(cur, prot.dataset_id, str(uuid.uuid4())) == []      # another owner: nothing
            assert gstore.charge_budgets(cur, prot.dataset_id, owner, 1.5) == sorted([made.dataset_id, std.dataset_id])
            db.commit()
            assert gstore.charge_budgets(cur, prot.dataset_id, owner, 1.5) is None   # fits the root (3.0) but not the copy (2.0)
            # the refusal left no partial charge even before the caller does anything (savepoint), and a counts-only
            # audit row of the refusal can be written and committed, like the noise page does
            assert {b["dataset_id"]: b["spent"] for b in gstore.lineage_budgets(cur, prot.dataset_id, owner)} == {
                made.dataset_id: 1.5, std.dataset_id: 1.5}
            cur.execute("INSERT INTO _fd.plugin_audit (resource, actor, action, after_state) VALUES ('gdpr_noise', %s, 'refused', %s)",
                        (owner, json.dumps({"dataset_id": prot.dataset_id, "epsilon": 1.5, "budgets": 2})))
            db.commit()
            assert {b["dataset_id"]: b["spent"] for b in gstore.lineage_budgets(cur, prot.dataset_id, owner)} == {
                made.dataset_id: 1.5, std.dataset_id: 1.5}
            assert gstore.charge_budgets(cur, prot.dataset_id, owner, 0.5) == sorted([made.dataset_id, std.dataset_id])
            assert gstore.charge_budgets(cur, prot.dataset_id, owner, 0.1) is None   # the copy is now used up
            db.rollback()
            # the original is deleted (its copy's source_dataset_id becomes NULL): the copy is the root now and is still charged
            cur.execute("UPDATE _fd.fl_epsilon_budget SET spent = 0 WHERE dataset_id = %s", (std.dataset_id,))
            assert purge.drop_datasets(cur, owner, [made.table_name]) == 1
            db.commit()
            cur.execute("SELECT source_dataset_id FROM _fd.dataset_versions WHERE dataset_id = %s", (std.dataset_id,))
            assert cur.fetchone()[0] is None
            assert [b["dataset_id"] for b in gstore.lineage_budgets(cur, prot.dataset_id, owner)] == [std.dataset_id]
            assert gstore.charge_budgets(cur, prot.dataset_id, owner, 0.5) == [std.dataset_id]
            assert gstore.lineage_budgets(cur, prot.dataset_id, owner)[0]["spent"] == 0.5
            db.rollback()
            original_gone = True
            chain_checked = True
        else:
            print("NOTE: _fd.fl_epsilon_budget does not exist here (the FL kernel SQL was not applied): "
                  "the budget-chain part of the scenario is skipped; everything else runs.")
        released = dp.release_means({"bmi": ([float(r[pos["bmi"]]) for r in rows if r[pos["bmi"]] != ""], 10, 80)}, 1.0, len(rows))
        assert released[0].scale == pytest.approx(70 / (400 * 1.0)) and released[0].n == 400
        gstore.save_noise_run(cur, std.dataset_id, owner, 1.0, 1, True)
        cur.execute("INSERT INTO _fd.plugin_audit (resource, actor, action, after_state) VALUES ('gdpr_risk', %s, 'create', %s)",
                    (owner, json.dumps({"k": 1})))
    db.commit()

    with db.cursor() as cur:
        main = [std.table_name, prot.table_name] if original_gone else [made.table_name, std.table_name, prot.table_name]
        ids = (made.dataset_id, std.dataset_id, prot.dataset_id)
        assert purge.drop_datasets(cur, owner, main) == len(main)
        gstore.assert_erased(cur, ids, owner)                                            # the rows went with their datasets
        cur.execute("SELECT count(*) FROM _fd.plugin_audit WHERE actor = %s AND resource LIKE 'gdpr\\_%%'", (owner,))
        assert cur.fetchone()[0] == (2 if chain_checked else 1)    # the audit rows survive a dataset drop
        gstore.purge_owner_rows(cur, owner)                                         # the guest purge removes it
        gstore.assert_owner_clear(cur, owner)
    db.commit()


def test_gdpr_end_to_end_and_clean_up(app, monkeypatch):
    owner, tables = str(uuid.uuid4()), []
    with app.app_context():
        db = get_db()
        with db.cursor() as cur:
            if not gstore.tables_ready(cur):
                pytest.skip("the GDPR, standardisation or audit tables do not exist or are not granted here")
        try:
            scenario(db, owner, tables, monkeypatch)
        finally:
            db.rollback()
            with db.cursor() as cur:
                for t in tables:
                    cur.execute(f'DROP TABLE IF EXISTS _fd."{t}"')
                cur.execute("DELETE FROM _fd.plugin_audit WHERE actor = %s AND resource LIKE 'gdpr\\_%%'", (owner,))
                # budgets first: they have no owner and no foreign key, so they would outlive a failed run
                cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
                if cur.fetchone()[0]:
                    cur.execute(f"DELETE FROM _fd.fl_epsilon_budget WHERE dataset_id IN ({OWN_DATASETS})", (owner,))
                    if BUDGET_IDS:
                        cur.execute("DELETE FROM _fd.fl_epsilon_budget WHERE dataset_id = ANY(%s)", (list(BUDGET_IDS),))
                cur.execute("DELETE FROM _fd.metadata_tables WHERE owner_id = %s", (owner,))
            db.commit()
        with db.cursor() as cur:
            for table in GDPR_TABLES + ("_fd.dataset_versions", "_fd.std_mappings", "_fd.std_reports", "_fd.metadata_tables"):
                cur.execute(f"SELECT count(*) FROM {table} WHERE owner_id = %s", (owner,))
                assert cur.fetchone()[0] == 0, table
            cur.execute("SELECT count(*) FROM _fd.plugin_audit WHERE actor = %s", (owner,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT to_regclass('_fd.fl_epsilon_budget')")
            if cur.fetchone()[0]:
                cur.execute(f"SELECT count(*) FROM _fd.fl_epsilon_budget WHERE dataset_id IN ({OWN_DATASETS})", (owner,))
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT count(*) FROM _fd.fl_epsilon_budget WHERE dataset_id = ANY(%s)", (list(BUDGET_IDS),))
                assert cur.fetchone()[0] == 0                        # also the ones of datasets the scenario deleted itself
        BUDGET_IDS.clear()
