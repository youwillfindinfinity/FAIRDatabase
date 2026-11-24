"""Live: the loader against the real database. Leaves nothing behind."""
import uuid

import pytest

from app import get_db
from src.datasets import loader


def test_creates_and_cleans_up(app):
    owner = str(uuid.uuid4())
    created = None
    with app.app_context():
        db = get_db()
        try:
            with db.cursor() as cur:
                created = loader.create_owned_dataset(
                    cur, owner_id=owner, name="live_loader_test", columns=["a", "b"],
                    rows=[["p1", "1", "2"], ["p2", "3", "4"]], patient_col="pid",
                    description="live test", origin="test")
            db.commit()
            with db.cursor() as cur:
                cur.execute("SELECT to_regclass(%s)", (f'_fd."{created.chunk_tables[0]}"',))
                assert cur.fetchone()[0] is not None
                cur.execute("SELECT owner_id::text FROM _fd.metadata_tables WHERE id = %s", (created.dataset_id,))
                assert cur.fetchone()[0] == owner
                cur.execute(f'SELECT count(*) FROM _fd."{created.chunk_tables[0]}"')
                assert cur.fetchone()[0] == 2
        finally:
            db.rollback()
            with db.cursor() as cur:
                if created:
                    for t in created.chunk_tables:
                        cur.execute(f'DROP TABLE IF EXISTS _fd."{t}"')
                cur.execute("DELETE FROM _fd.metadata_tables WHERE owner_id = %s", (owner,))
            db.commit()
