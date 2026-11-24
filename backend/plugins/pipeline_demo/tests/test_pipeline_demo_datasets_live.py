"""Live: load the PFAS data through the demo, check ownership and cleanup."""
import pytest

from app import get_db


def _need_marker_table(app):
    with app.app_context(), get_db().cursor() as cur:
        cur.execute("SELECT to_regclass('_fd.pipeline_demo_datasets')")
        if cur.fetchone()[0] is None:
            pytest.skip("_fd.pipeline_demo_datasets does not exist (002_datasets.sql not applied)")


class TestLoadPfas:
    def test_load_and_clean_up(self, app, logged_in_user):
        _need_marker_table(app)
        client, user = logged_in_user
        try:
            assert client.post("/demo/sessions", data={"story": "pfas"}).status_code == 302
            r = client.post("/demo/datasets/load")
            if r.status_code == 403:
                pytest.skip("the test user could not be given tester rights on this database")
            assert r.status_code == 302
            with app.app_context(), get_db().cursor() as cur:
                cur.execute(
                    "SELECT d.site, d.role, m.owner_id::text, m.table_name FROM _fd.pipeline_demo_datasets d "
                    "JOIN _fd.metadata_tables m ON m.id = d.dataset_id WHERE d.owner_id = %s ORDER BY d.site",
                    (str(user.id),))
                rows = cur.fetchall()
                assert [r[0] for r in rows] == ["Harbourview Clinic", "Ridgeway Medical Centre", "St. Elara Hospital"]
                assert all(r[1] == "main" and r[2] == str(user.id) for r in rows)
                for r in rows:
                    cur.execute("SELECT to_regclass(%s)", (f'_fd."{r[3]}"',))
                    assert cur.fetchone()[0] is not None
                    cur.execute(f'SELECT count(*) FROM _fd."{r[3]}"')
                    assert cur.fetchone()[0] == 400
            # second click: nothing new
            client.post("/demo/datasets/load")
            with app.app_context(), get_db().cursor() as cur:
                cur.execute("SELECT count(*) FROM _fd.pipeline_demo_datasets WHERE owner_id = %s", (str(user.id),))
                assert cur.fetchone()[0] == 3
            assert client.post("/demo/datasets/add-site").status_code == 302
            with app.app_context(), get_db().cursor() as cur:
                cur.execute("SELECT count(*) FROM _fd.pipeline_demo_datasets WHERE owner_id = %s", (str(user.id),))
                assert cur.fetchone()[0] == 4
        finally:
            client.post("/demo/history/delete")
            with app.app_context(), get_db().cursor() as cur:
                cur.execute("SELECT count(*) FROM _fd.metadata_tables WHERE owner_id = %s", (str(user.id),))
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT count(*) FROM _fd.pipeline_demo_datasets WHERE owner_id = %s", (str(user.id),))
                assert cur.fetchone()[0] == 0
                cur.execute("DELETE FROM _fd.plugin_audit WHERE actor = %s AND resource LIKE 'pipeline_demo_%%'",
                            (str(user.id),))
                get_db().commit()
