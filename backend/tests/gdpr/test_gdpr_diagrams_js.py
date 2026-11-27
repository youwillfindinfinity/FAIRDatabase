"""The number formatting of the diagrams' script, run in node (skipped without node). One source: the function is cut out
of ``_diagrams.html`` itself, so the test cannot drift from the page."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[3] / "frontend" / "templates" / "gdpr" / "_diagrams.html"


def num_source():
    m = re.search(r"function num\(x\) \{.*?\}", TEMPLATE.read_text(encoding="utf-8"))
    assert m, "num() is not in _diagrams.html"
    return m.group(0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_whole_numbers_and_small_numbers_are_printed_as_they_are_to_three_significant_digits():
    values = [100, 200, 250, 1000, 0.5, 0.0123, 12345, 7.389056, 0.1, 10, 1e-7]
    script = num_source() + f"; console.log(JSON.stringify({json.dumps(values)}.map(num)));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout
    assert json.loads(out) == ["100", "200", "250", "1000", "0.5", "0.0123", "12300", "7.39", "0.1", "10", "1e-7"]


def test_the_function_is_the_one_the_page_uses():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert html.count("function num(") == 1 and "num(r.v)" in html and "num(p.epsilon)" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("name", ["_diagrams.html", "protect.html"])
def test_every_inline_script_of_the_gdpr_pages_is_valid_javascript(name, tmp_path):
    if not (TEMPLATE.parent / name).exists():
        pytest.skip(f"{name} comes with a later task")
    html = (TEMPLATE.parent / name).read_text(encoding="utf-8")
    blocks = re.findall(r"<script>\n(.*?)</script>", html, re.S)
    assert blocks, name
    for i, code in enumerate(blocks):
        assert "{{" not in code and "{%" not in code
        f = tmp_path / f"{i}.js"
        f.write_text(code, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, (name, r.stderr[:300])


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_bind_noise_finds_the_bounds_of_a_column_whose_name_contains_quotes():
    html = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"  function bindNoise\(svg, form\) \{.*?\n  \}\n", html, re.S)
    assert m and "form.elements[" in m.group(0) and "[name='lo__" not in m.group(0)
    script = num_source() + """
    var seen = null;
    function drawNoise(svg, p) { seen = p; }
    """ + m.group(0) + """
    var names = ["a'b", 'c"d', "e]f"];
    names.forEach(function (name) {
      var elements = {};
      elements["lo__" + name] = {value: "1,5"}; elements["hi__" + name] = {value: "9"};
      var form = {elements: elements, addEventListener: function () {},
        querySelector: function (s) { return s === "#epsilon" ? {value: "2"} : null; },
        querySelectorAll: function () { return [{checked: true, value: name}]; }};
      var svg = {getAttribute: function (k) { return {"data-n": "400", "data-columns": "1", "data-epsilon": "1", "data-lo": "0", "data-hi": "1"}[k] || ""; },
                 parentNode: {querySelector: function () { return null; }}};
      bindNoise(svg, form);
      console.log(JSON.stringify([seen.lo, seen.hi, seen.epsilon, seen.columns]));
    });
    """
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:300]
    assert [json.loads(l) for l in out.stdout.splitlines()] == [[1.5, 9, 2, 1]] * 3
