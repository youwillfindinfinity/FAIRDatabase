"""With the plugin switched off, or outside a demo session, nothing changes."""
from flask import render_template_string

from app import create_app


def test_disabled_plugin_is_not_mounted(monkeypatch):
    monkeypatch.setenv("FAIRDB_PLUGINS_DISABLED", "pipeline_demo")
    app = create_app()
    assert not any(r.rule.startswith("/demo") for r in app.url_map.iter_rules())


def test_layout_outside_a_demo_session_has_no_demo_markup():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_request_context("/dashboard/"):
        html = render_template_string(
            '{% extends "dashboard/layout.html" %}{% block content %}x{% endblock %}'
        )
    assert "pd-overlay" not in html and "/demo/api/" not in html
