"""With the plugin switched off, or outside a demo session, nothing changes."""
import os
import subprocess
import sys
from pathlib import Path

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


def test_disabled_plugin_registers_nothing_in_a_fresh_interpreter():
    backend = Path(__file__).resolve().parents[3]
    code = (
        "import sys\n"
        "from app import create_app\n"
        "from kernel import overlays, trace\n"
        "create_app()\n"
        "print('plugins.pipeline_demo.routes' in sys.modules)\n"
        "print(len(trace._listeners))\n"
        "print(len(overlays._overlays))\n"
    )
    env = dict(os.environ)
    env.pop("FAIRDB_PLUGINS", None)
    env.update(
        SECRET_KEY="abcdefghijklmnopqrstuvwxyz123456",
        FAIRDB_PLUGINS_DISABLED="pipeline_demo",
        PYTHONPATH=os.pathsep.join([str(backend), str(backend.parent)]),
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=backend, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    imported, listeners, overlay_count = out.stdout.split()[-3:]
    assert imported == "False" and listeners == "0" and overlay_count == "0"
