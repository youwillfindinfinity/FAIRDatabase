"""promote_to_tester against the real database, using a throwaway user id."""
import uuid

from app import get_db
from src.auth.tester import promote_to_tester


def test_promotion_or_graceful_fallback(app):
    uid = str(uuid.uuid4())
    with app.app_context():
        db = get_db()
        cur = db.cursor()
        cur.execute("SELECT 'tester' = ANY(enum_range(NULL::_fd.user_role)::text[])")
        has_tester = cur.fetchone()[0]
        cur.execute("INSERT INTO _fd.user_roles (user_id, role) VALUES (%s, 'visualizer')", (uid,))
        db.commit()
        try:
            result = promote_to_tester(db, uid)
            cur.execute("SELECT role::text FROM _fd.user_roles WHERE user_id = %s", (uid,))
            role = cur.fetchone()[0]
            if has_tester:
                assert result is True and role == "tester"
                cur.execute("SELECT count(*) FROM _fd.role_audit WHERE user_id = %s", (uid,))
                assert cur.fetchone()[0] == 1
            else:
                assert result is False and role == "visualizer"
        finally:
            db.rollback()
            cur.execute("DELETE FROM _fd.role_audit WHERE user_id = %s", (uid,))
            cur.execute("DELETE FROM _fd.user_roles WHERE user_id = %s", (uid,))
            db.commit()
            cur.close()
