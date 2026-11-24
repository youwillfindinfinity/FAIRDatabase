"""The guest purge hook of horizontal FL deletes the guest's tasks (children cascade)."""
from kernel import guests  # noqa: F401
from plugins.horizontal_fl import db as fl_db, routes  # noqa: F401  (import registers the hook)


class Cur:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), params))


def test_purge_deletes_tasks_created_by_the_guest():
    cur = Cur()
    fl_db.purge_user_tasks(cur, "u1")
    assert cur.calls == [("DELETE FROM _fd.fl_tasks WHERE created_by = %s", ("u1",))]


def test_hook_is_registered_with_the_guest_purge():
    from src.auth import guest
    assert fl_db.purge_user_tasks in guest._purge_hooks
