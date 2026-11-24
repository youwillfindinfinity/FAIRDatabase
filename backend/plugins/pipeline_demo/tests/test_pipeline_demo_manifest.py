"""The pipeline demo plugin is discovered, and its SQL respects its prefix."""
from pathlib import Path

from kernel.loader import _violates_table_prefix, discover_plugins
from plugins.pipeline_demo import mode

PLUGIN_DIR = Path(__file__).resolve().parents[1]


def test_manifest():
    from plugins.pipeline_demo.plugin import PLUGIN

    assert PLUGIN.name == "pipeline_demo"
    assert PLUGIN.url_prefix == "/demo"
    assert PLUGIN.table_prefix == "pipeline_demo_"
    assert PLUGIN.nav["path"] == ""  # sidebar link goes to /demo/
    assert "tester" in PLUGIN.roles_required


def test_discovered_by_the_loader(monkeypatch):
    monkeypatch.delenv("FAIRDB_PLUGINS", raising=False)
    monkeypatch.delenv("FAIRDB_PLUGINS_DISABLED", raising=False)
    names = [lp.manifest.name for lp in discover_plugins()]
    assert "pipeline_demo" in names


def test_sql_stays_inside_the_plugin_prefix():
    for path in PLUGIN_DIR.glob("sql/*.sql"):
        assert _violates_table_prefix(path.read_text(), "pipeline_demo_") is None, path


def test_mode_defaults_to_local(monkeypatch, caplog):
    monkeypatch.setattr(mode, "_warned", set())
    monkeypatch.delenv("FAIRDB_DEMO_MODE", raising=False)
    assert mode.demo_mode() == "local"
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "")
    assert mode.demo_mode() == "local"
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "HOSTED")
    assert mode.demo_mode() == "hosted"
    monkeypatch.setenv("FAIRDB_DEMO_MODE", " local ")
    assert mode.demo_mode() == "local"
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "nonsense")
    with caplog.at_level("WARNING"):
        assert mode.demo_mode() == "hosted"
    assert "nonsense" in caplog.text


def test_unknown_mode_warns_once_per_distinct_value(monkeypatch, caplog):
    monkeypatch.setattr(mode, "_warned", set())
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "typo")
    with caplog.at_level("WARNING"):
        assert mode.demo_mode() == "hosted"
        assert mode.demo_mode() == "hosted"
    assert caplog.text.count("typo") == 1
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "other")
    with caplog.at_level("WARNING"):
        mode.demo_mode()
    assert caplog.text.count("other") == 1


def test_guest_accounts_flag(monkeypatch):
    from flask import Flask

    monkeypatch.delenv("FAIRDB_GUEST_ACCOUNTS", raising=False)
    assert mode.guest_accounts_enabled() is False
    monkeypatch.setenv("FAIRDB_GUEST_ACCOUNTS", "true")
    assert mode.guest_accounts_enabled() is True
    flask_app = Flask(__name__)
    with flask_app.app_context():  # inside an app the core config decides
        flask_app.config["GUEST_ACCOUNTS"] = False
        assert mode.guest_accounts_enabled() is False
        flask_app.config["GUEST_ACCOUNTS"] = True
        assert mode.guest_accounts_enabled() is True


def test_dataset_marker_migration_is_declared():
    from plugins.pipeline_demo.plugin import PLUGIN
    assert PLUGIN.sql_migrations == ["sql/001_schema.sql", "sql/002_datasets.sql"]
    sql = (PLUGIN_DIR / "sql" / "002_datasets.sql").read_text()
    assert "_fd.pipeline_demo_datasets" in sql and "ON DELETE CASCADE" in sql
    assert "UNIQUE (session_id, site)" in sql
