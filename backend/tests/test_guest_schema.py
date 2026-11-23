"""guest_schema.sql adds the guest role and the guest_accounts table."""
from app import _apply_schema, get_db


def test_guest_schema_applies_twice_and_creates_role_and_table(app):
    _apply_schema(app, ["guest_schema.sql"])
    _apply_schema(app, ["guest_schema.sql"])  # idempotent
    with app.app_context():
        cur = get_db().cursor()
        cur.execute("SELECT 'guest' = ANY(enum_range(NULL::_fd.user_role)::text[])")
        assert cur.fetchone()[0] is True
        cur.execute("SELECT to_regclass('_fd.guest_accounts') IS NOT NULL")
        assert cur.fetchone()[0] is True
        cur.close()


def test_guest_schema_is_in_the_boot_order():
    import inspect

    import app as app_module

    src = inspect.getsource(app_module._apply_schema)
    assert src.index('"rbac_schema.sql"') < src.index('"guest_schema.sql"')
