"""A tester sees only their own datasets on the visualization pages and never manages grants."""
import pytest
from flask import Blueprint, Flask, g

from src.auth import decorators
from src.dashboard import routes as dash_routes
from src.visualization import routes as viz_routes

OWN = {"name": "mine", "rows": 10, "columns": 3}
OTHER = {"name": "theirs", "rows": 1000, "columns": 30}


class _Resp:
    status_code = 200

    def __init__(self, tables):
        self._tables = tables

    def json(self):
        return {
            "success": True,
            "tables": self._tables,
            "summary": {"total_datasets": len(self._tables), "total_rows": 1010,
                        "total_columns": 33, "avg_rows": 505},
            "metadata": [{"table_name": t["name"]} for t in self._tables],
        }


@pytest.fixture
def ctx(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "test"
    app.config.update(TESTING=True, SUPABASE_SERVICE_ROLE_KEY="k")
    main = Blueprint("main_routes", __name__)
    main.add_url_rule("/", "index", lambda: "home")
    app.register_blueprint(main)
    app.register_blueprint(viz_routes.routes, url_prefix="/visualization")
    captured = {}

    @app.before_request
    def _db():
        g.db = object()

    monkeypatch.setattr(viz_routes, "render_template",
                        lambda tpl, **kw: captured.update(kw) or "rendered")
    monkeypatch.setattr(decorators, "get_db", lambda: object())
    monkeypatch.setattr(decorators, "guest_is_active", lambda db, uid: True)
    monkeypatch.setattr(viz_routes, "filter_readable_tables",
                        lambda cur, tables, uid, role: [t for t in tables if t == "mine"])

    class _Cm:
        def cursor(self): return self
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(viz_routes, "validate_table_exists", lambda c, t: True)
    monkeypatch.setattr(viz_routes, "assert_can_read_table", lambda *a: None)
    monkeypatch.setattr(viz_routes, "call_visualization_edge_function",
                        lambda *a: {"success": False, "error": "x"})

    def run(role, edge_tables, path="/visualization/"):
        monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
        if edge_tables is None:
            monkeypatch.setattr(viz_routes.requests, "post",
                                lambda *a, **k: (_ for _ in ()).throw(
                                    viz_routes.requests.exceptions.ConnectionError()))
            monkeypatch.setattr(viz_routes, "get_available_datasets",
                                lambda conn: [dict(OWN), dict(OTHER)])
        else:
            monkeypatch.setattr(viz_routes.requests, "post",
                                lambda *a, **k: _Resp(edge_tables))
        # the stub connection must give filter_readable_tables a cursor
        app.before_request_funcs[None] = [lambda: setattr(g, "db", _Cm())]
        captured.clear()
        client = app.test_client()
        with client.session_transaction() as s:
            s["user"], s["email"] = "u1", "u@test.com"
        assert client.get(path).status_code == 200
        return captured["stats_data"]

    return run


@pytest.mark.parametrize("path", ["/visualization/", "/visualization/dataset/mine"])
@pytest.mark.parametrize("edge", [[dict(OWN), dict(OTHER)], None])
def test_tester_sees_only_own_tables(ctx, path, edge):
    stats = ctx("tester", edge, path)
    assert [t["name"] for t in stats["tables"]] == ["mine"]
    assert stats["summary"]["total_datasets"] == 1
    assert stats["summary"]["total_rows"] == 10
    assert stats["summary"]["total_columns"] == 3
    assert [m["table_name"] for m in stats["metadata"]] == (["mine"] if edge else [])


def test_other_roles_keep_the_full_list(ctx):
    stats = ctx("curator", [dict(OWN), dict(OTHER)])
    assert [t["name"] for t in stats["tables"]] == ["mine", "theirs"]
    assert stats["summary"]["total_datasets"] == 2


def test_tester_with_no_own_tables_gets_no_stats(ctx):
    assert ctx("tester", [dict(OTHER)]) is None


def test_tester_has_no_manageable_datasets(monkeypatch):
    app = Flask(__name__)
    with app.test_request_context():
        g.role, g.user = "tester", "u1"

        class _Boom:
            def cursor(self):
                raise AssertionError("a tester must not query for manageable datasets")

        assert dash_routes._manageable_datasets(_Boom()) == {}


def test_tester_whose_ownership_lookup_fails_gets_no_stats(ctx, monkeypatch):
    def boom(cur, tables, uid, role):
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(viz_routes, "filter_readable_tables", boom)
    assert ctx("tester", [dict(OWN), dict(OTHER)]) is None


@pytest.mark.parametrize("bad", [
    {"name": "mine", "rows": None, "columns": 3},
    {"name": "mine", "rows": "ten", "columns": 3},
    {"name": "mine", "rows": 10},
])
def test_tester_with_a_malformed_stats_payload_fails_closed(ctx, bad):
    assert ctx("tester", [bad, dict(OTHER)]) is None
