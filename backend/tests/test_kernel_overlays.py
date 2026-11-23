"""kernel.overlays: plugin templates shown on top of the core layout."""
import logging

import pytest
from flask import render_template_string
from jinja2 import ChoiceLoader, DictLoader

from kernel import overlays


@pytest.fixture(autouse=True)
def _remove_test_overlays():
    # Only remove what these tests add: plugins (e.g. the pipeline demo) may register
    # their own overlays while create_app() runs inside a test, and must keep them.
    yield
    for name in [k for k in overlays._overlays if k.startswith("t_")]:
        del overlays._overlays[name]


def test_active_lists_templates_whose_condition_holds():
    overlays.register("t_a.html", lambda: True)
    overlays.register("t_b.html", lambda: False)
    shown = overlays.active()
    assert "t_a.html" in shown and "t_b.html" not in shown


def test_registering_again_replaces_the_condition():
    overlays.register("t_a.html", lambda: False)
    overlays.register("t_a.html", lambda: True)
    assert "t_a.html" in overlays.active()


def test_failing_condition_is_skipped(caplog):
    def broken():
        raise RuntimeError("boom")

    overlays.register("t_broken.html", broken)
    with caplog.at_level(logging.ERROR):
        assert "t_broken.html" not in overlays.active()
    assert "overlay condition" in caplog.text


def _render_layout(app):
    with app.test_request_context("/dashboard/"):
        return render_template_string(
            '{% extends "dashboard/layout.html" %}{% block content %}x{% endblock %}'
        )


def test_layout_includes_active_overlays():
    from app import create_app

    app = create_app()
    app.config["TESTING"] = True
    app.jinja_loader = ChoiceLoader(
        [app.jinja_loader, DictLoader({"t_overlay.html": '<div id="t-overlay"></div>'})]
    )
    overlays.register("t_overlay.html", lambda: True)
    assert 'id="t-overlay"' in _render_layout(app)


def test_layout_leaves_out_overlays_whose_condition_is_false():
    from app import create_app

    app = create_app()
    app.config["TESTING"] = True
    app.jinja_loader = ChoiceLoader(
        [app.jinja_loader, DictLoader({"t_hidden.html": '<div id="t-hidden"></div>'})]
    )
    overlays.register("t_hidden.html", lambda: False)
    assert 't-hidden' not in _render_layout(app)


def test_missing_overlay_template_is_skipped_with_a_warning(caplog):
    from app import create_app

    app = create_app()
    app.config["TESTING"] = True
    overlays.register("t_missing.html", lambda: True)
    with caplog.at_level(logging.WARNING):
        html = _render_layout(app)
    assert "</body>" in html
    assert "t_missing.html" in caplog.text


def test_overlay_template_with_a_syntax_error_is_skipped_with_a_warning(caplog):
    from app import create_app

    app = create_app()
    app.config["TESTING"] = True
    app.jinja_loader = ChoiceLoader(
        [app.jinja_loader, DictLoader({"t_broken_tpl.html": "{% if %}"})]
    )
    overlays.register("t_broken_tpl.html", lambda: True)
    with caplog.at_level(logging.WARNING):
        html = _render_layout(app)
        _render_layout(app)
    assert "</body>" in html
    assert caplog.text.count("t_broken_tpl.html") == 1
    assert "TemplateSyntaxError" in caplog.text
