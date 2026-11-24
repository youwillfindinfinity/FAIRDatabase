"""The overlay renders on layout pages inside a demo session only."""
from flask import render_template_string, session

from app import create_app


def render(app, path, in_session):
    with app.test_request_context(path):
        if in_session:
            session["demo_session_id"] = 1
        return render_template_string(
            '{% extends "dashboard/layout.html" %}{% block content %}x{% endblock %}'
        )


def test_overlay_inside_a_session():
    app = create_app()
    app.config["TESTING"] = True
    html = render(app, "/dashboard/", True)
    assert 'id="pd-overlay"' in html and 'id="pd-drawer"' in html
    assert "/demo/api/state" in html and "/demo/api/events" in html


def test_no_overlay_outside_a_session():
    app = create_app()
    app.config["TESTING"] = True
    assert 'id="pd-overlay"' not in render(app, "/dashboard/", False)


def test_no_overlay_on_other_demo_pages_but_the_board_has_it():
    app = create_app()
    app.config["TESTING"] = True
    assert 'id="pd-overlay"' not in render(app, "/demo/stories", True)
    assert 'id="pd-overlay"' in render(app, "/demo/board", True)
