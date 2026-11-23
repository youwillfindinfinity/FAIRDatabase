"""POST /auth/guest against the real Supabase and database.

Note: ``_apply_schema(app, ["guest_schema.sql"])`` permanently adds the ``guest`` value to
``_fd.user_role`` on the target database (idempotent; Postgres cannot drop an enum value).
"""
import pytest

from app import _apply_schema, get_db
from config import supabase_extension
from src.auth import guest


@pytest.fixture
def guest_app(app):
    _apply_schema(app, ["guest_schema.sql"])
    with app.app_context():
        cur = get_db().cursor()
        cur.execute("SELECT 'tester' = ANY(enum_range(NULL::_fd.user_role)::text[])")
        has_tester = cur.fetchone()[0]
        cur.close()
    if not has_tester:
        pytest.skip(
            "this database predates the _fd ownership handover in scripts/bootstrap.sh, "
            "so guest_schema.sql could not add the tester role (fresh installs are fine)"
        )
    app.config["GUEST_ACCOUNTS"] = True
    yield app
    app.config["GUEST_ACCOUNTS"] = False


def test_route_is_hidden_when_guest_accounts_are_off(app):
    app.config["GUEST_ACCOUNTS"] = False
    assert app.test_client().post("/auth/guest").status_code == 404


def test_guest_signs_in_and_is_purged(guest_app):
    client = guest_app.test_client()
    user_id = None
    try:
        resp = client.post("/auth/guest", data={"next": "/demo/board"})
        assert resp.status_code == 302 and resp.headers["Location"].endswith("/demo/board")
        with client.session_transaction() as sess:
            user_id, is_guest = sess["user"], sess["is_guest"]
        assert is_guest is True
        with guest_app.app_context():
            db = get_db()
            cur = db.cursor()
            cur.execute("SELECT role::text FROM _fd.user_roles WHERE user_id = %s", (user_id,))
            assert cur.fetchone()[0] == "tester"
            assert guest.guest_is_active(db, user_id) is True
            guest.purge_guest(supabase_extension.client.auth.admin, db, user_id)
            assert guest.guest_is_active(db, user_id) is False
            cur.execute("SELECT 1 FROM _fd.user_roles WHERE user_id = %s", (user_id,))
            assert cur.fetchone() is None
            cur.close()
        # A purged guest's session is ended on the next protected request.
        resp = client.get("/dashboard/")
        assert resp.status_code == 302
        with client.session_transaction() as sess:
            assert "user" not in sess
    finally:
        if user_id is None:
            with client.session_transaction() as sess:
                user_id = sess.get("user")
        if user_id:
            with guest_app.app_context():
                try:
                    guest.purge_guest(supabase_extension.client.auth.admin, get_db(), user_id)
                except Exception:  # noqa: BLE001 - already purged is fine
                    pass
