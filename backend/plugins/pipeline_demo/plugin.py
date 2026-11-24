"""Manifest of the pipeline demo plugin. See README.md."""
from kernel.plugin import Plugin

from .routes import routes

PLUGIN = Plugin(
    name="pipeline_demo",
    version="0.1.0",
    url_prefix="/demo",
    blueprint=routes,
    sql_migrations=["sql/001_schema.sql", "sql/002_datasets.sql"],
    required_packages=["yaml"],
    # Every signed-in role, including testers (temporary guest accounts), can take the demo.
    roles_required=("admin", "curator", "accessor", "visualizer", "tester"),
    templates_dir="templates",
    nav={
        "label": "Pipeline demo: GDPR · FAIR · Standardisation · FL",
        "icon": "graduation-cap",
        "path": "",
    },
)
