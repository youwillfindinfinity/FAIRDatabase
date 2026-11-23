"""Routes of the pipeline demo plugin. See README.md."""
from flask import Blueprint, render_template, session

routes = Blueprint("pipeline_demo_routes", __name__)


@routes.get("/")
def start():
    logged_in = bool(session.get("user"))
    return render_template(
        "pipeline_demo/start.html",
        base_template="dashboard/layout.html" if logged_in else "auth/login_layout.html",
        stories=[],
        logged_in=logged_in,
    )
