"""The demo plugins talk to the app through ``kernel`` only: no ``src.*`` imports.

Plugin tests are excluded (as in imagehub): they may import the app to test it."""
import ast
import os

import pytest

PLUGINS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins")


def _py_files(plugin):
    for folder, _, names in os.walk(os.path.join(PLUGINS, plugin)):
        if "__pycache__" in folder or os.sep + "tests" in folder:
            continue
        for name in names:
            if name.endswith(".py"):
                yield os.path.join(folder, name)


def _src_imports(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
        else:
            continue
        for name in names:
            if name == "src" or name.startswith("src."):
                yield node.lineno, name


@pytest.mark.parametrize("plugin", ["horizontal_fl", "vertical_fl", "pipeline_demo"])
def test_plugin_imports_nothing_from_src(plugin):
    files = list(_py_files(plugin))
    assert files, plugin
    offenders = [(p, *hit) for p in files for hit in _src_imports(p)]
    assert not offenders, offenders
