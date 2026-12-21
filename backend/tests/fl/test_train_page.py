"""The training page: sites, the contract card, diagram 1, the charts and the honesty text (stub database; node for the script)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from fl_helpers import USER
from kernel import fl as kfl
from plugins.horizontal_fl import db as fl_db, train_routes as tr
from src.auth import decorators

TEMPLATES = Path(__file__).resolve().parents[2] / "plugins" / "horizontal_fl" / "templates" / "horizontal_fl"
PAGE = TEMPLATES / "train.html"


@pytest.fixture
def page(ctx, monkeypatch):
    monkeypatch.setattr(tr.kfl, "lineages", lambda cur, owner: [
        {"id": 1, "name": "st_elara", "reads": "protected", "ready": True},
        {"id": 2, "name": "ridgeway", "reads": "standardised", "ready": True},
        {"id": 3, "name": "northgate", "reads": "original", "ready": False}])
    monkeypatch.setattr(tr.jobs, "announce", lambda db, owner: ctx.announced.append(owner))
    monkeypatch.setattr(tr.fl_db, "latest_run", lambda conn, owner: ctx.latest)
    monkeypatch.setattr(tr.fl_db, "runs_ready", lambda cur: True)
    ctx.announced, ctx.latest = [], None
    return ctx


def get(c):
    r = c.get("/fl/train")
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_the_page_lists_the_sites_and_says_which_need_standardising_with_a_link(page):
    html = get(page)
    assert html.count('class="ft-site"') == 3                                   # one entry per lineage, never a copy listed again
    assert 'value="1"' in html and "its protected copy" in html and "its standardised copy" in html
    assert 'value="3" aria-label="Use northgate as a site" disabled' in html and "standardise it for me" not in html and "ft-std" not in html
    assert "not standardised" in html and 'href="/standardise/3/map"' in html and 'data-guide="fl-standardise-link"' in html
    assert 'value="infant_shannon_12m" selected' in html and "Body mass index" in html and "Person" not in html.split('id="ft-target"')[1].split("</select>")[0]


def test_every_guide_target_and_the_honesty_text_are_on_the_page(page):
    html = get(page)
    for hook in ("fl-sites", "fl-target", "fl-epsilon", "fl-check-contract", "fl-enrol", "fl-start", "fl-contract", "fl-diagram", "fl-results", "fl-honesty"):
        assert f'data-guide="{hook}"' in html, hook
    for sentence in ("All the hospitals run on this one server", "each runs its own client", "Each hospital adds noise to its own training steps",
                     "the server never sees an un-noised update", "for replacing one patient", "fixed defaults", "never tuned on your data",
                     "counts, sums, sums of squares", "are exact and are <em>not</em> covered by epsilon", "reference only a simulation can draw",
                     "sees un-noised clipped updates"):
        assert sentence in html, sentence
    assert "one site's participation" not in html and "best single site" not in html
    assert "<noscript>" in html and 'id="ft-diagram-text"' in html and 'role="img"' in html and 'id="ft-compare-table"' in html   # text fallbacks


def test_the_page_opens_on_the_newest_run_and_announces_what_finished_meanwhile(page):
    page.latest = {"task_id": "t77"}
    html = get(page)
    assert 'data-resume="t77"' in html and page.announced == [USER]
    page.latest = None
    assert 'data-resume="' not in get(page)


def test_without_the_tables_the_page_says_so_in_one_plain_sentence(page, monkeypatch):
    monkeypatch.setattr(tr.fl_db, "runs_ready", lambda cur: False)
    assert "Training on datasets is not set up on this database yet; ask an admin." in get(page)


def test_a_tester_sees_the_round_cap_and_the_page_needs_a_role_that_may_train(page, monkeypatch):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "tester")
    assert 'max="40"' in get(page)
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "visualizer")
    assert page.get("/fl/train").status_code == 403


def script():
    text = PAGE.read_text(encoding="utf-8")
    return re.search(r"<script>\n(.*?)</script>", text, re.S).group(1)


def test_the_script_builds_the_page_from_numbers_and_text_only():
    code = script()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in code, banned
    assert "textContent" in code and "setAttribute" in code and "createElementNS" in code
    assert "/fl/train/contract" in code and "/fl/train/start" in code and "/progress" in code and "data-resume" in code and "compare" in code and "previous_task_id" not in code
    assert "prefers-reduced-motion" in code                                     # no animation when the user asked for none


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_script_is_valid_javascript_and_its_number_format_is_right(tmp_path):
    f = tmp_path / "t.js"
    f.write_text(script(), encoding="utf-8")
    assert subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=30).returncode == 0
    fn = re.search(r"function num\(x\) \{.*?\}", script()).group(0)
    values = [100, 200, 250, 1000, 0.5, 0.0123, 12345, 0.14049]
    out = subprocess.run(["node", "-e", fn + f"; console.log(JSON.stringify({json.dumps(values)}.map(num)));"], capture_output=True,
                         text=True, timeout=30, check=True).stdout
    assert json.loads(out) == ["100", "200", "250", "1000", "0.5", "0.0123", "12300", "0.14"]


def test_the_older_page_no_longer_claims_a_guarantee_and_links_to_the_new_one():
    old = (TEMPLATES / "federated_learning.html").read_text(encoding="utf-8")
    assert "satisfied via RDP" not in old and "Computed:" in old and 'href="/fl/train"' in old
    assert "REPLACING ONE PATIENT (sensitivity 2C)" in old and "un-noised clipped update" in old and "about threefold" not in old


HARNESS = r"""
class El {
  constructor(n) { this.n = n; this.kids = []; this.attrs = {}; this.hidden = false; this.disabled = false; this._t = ""; this.className = ""; this.style = {}; this.checked = true; this.value = "1"; this._q = {}; }
  get firstChild() { return this.kids[0] || null; }
  get textContent() { return this._t + this.kids.map(k => k.textContent).join(""); }
  set textContent(v) { this._t = String(v); this.kids = []; }
  appendChild(k) { this.kids.push(k); return k; }
  removeChild(k) { this.kids.splice(this.kids.indexOf(k), 1); return k; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; }
  querySelector(s) { return this._q[s] || (this._q[s] = new El(s)); }
  querySelectorAll() { return []; }
  addEventListener() {}
  all() { return [this].concat(...this.kids.map(k => k.all())); }
}
const ids = {};
global.window = {matchMedia: () => ({matches: true}), requestAnimationFrame() {}};
global.document = {getElementById: (i) => ids[i] || (ids[i] = new El(i)), createElement: (n) => new El(n), createElementNS: (ns, n) => new El(n), createTextNode: (s) => { const e = new El("#"); e.textContent = s; return e; }};
global.fetch = () => new Promise(() => {});
"""


def run_node(tmp_path, body):
    code = script().replace("})();", "window.T = {drawContract, drawDiagram, usable, reading, drawError, state};\n})();")
    f = tmp_path / "h.js"
    f.write_text(HARNESS + code + "\n" + body, encoding="utf-8")
    return subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30, check=True).stdout


CONTRACT = json.dumps({"input_dim": 3, "inputs": [{"concept": "bmi", "encoding": "number", "flag": False}], "left_out": [],
                       "sites": [{"label": "okSite", "status": "ok", "why": "complete", "rows": 300, "target_values": 280, "absent": 0, "missing_cells": 0},
                                 {"label": "impSite", "status": "imputed", "why": "1 concept(s) missing", "rows": 200, "target_values": 190, "absent": 1, "missing_cells": 0},
                                 {"label": "goneSite", "status": "left_out", "why": "cannot supply the target", "rows": 90, "target_values": 0, "absent": 0, "missing_cells": 0},
                                 {"label": "tinySite", "status": "too_small", "why": "fewer than 100 patients to train on", "rows": 110, "target_values": 105, "absent": 0, "missing_cells": 0}]})


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_too_small_site_has_its_own_mark_and_reason_is_not_drawn_and_switches_train_off(tmp_path):
    out = run_node(tmp_path, f"""
const c = {CONTRACT}; const T = window.T;
T.drawContract(c);
T.drawDiagram(c, 1, 5, null, 0.5);
const card = ids["ft-contract-sites"].kids.map(k => k.textContent);
const drawn = ids["ft-diagram"].all().map(e => e._t).filter(s => s.indexOf("patients stay here") >= 0);
console.log(JSON.stringify({{card, drawn, train_off: ids["ft-start"].disabled, status: ids["ft-status"].textContent, used: c.sites.filter(T.usable).length}}));
""")
    r = json.loads(out)
    assert r["used"] == 2 and r["drawn"] == ["300 patients stay here", "200 patients stay here"]
    assert r["card"][3].startswith("\u2717 too small to train on") and "fewer than 100 patients to train on" in r["card"][3]
    assert r["card"][0].startswith("\u2713 complete") and r["card"][1].startswith("\u26a0 imputed") and r["card"][2].startswith("\u2717 left out")
    assert r["train_off"] is True and "tinySite" in r["status"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_sentence_says_what_noise_cost_against_the_pooled_reference_and_the_round_table_and_legend_exist(tmp_path):
    out = run_node(tmp_path, """
const T = window.T; T.state.sites = 4;
const mk = (fr, po) => ({final: {federated: {r2: fr}, pooled: {r2: po}, alone: [{label: "a", r2: 0.1}]}, test_rows: 50});
const prev = {sites: 3, results: mk(0.177, 0.2)};
T.reading(mk(0.177, 0.30), {delta: 1e-5, clip_norm: 0.5}, prev, null); const big = ids["ft-reading"].textContent;
T.reading(mk(0.177, 0.178), {delta: 1e-5, clip_norm: 0.5}, prev, null); const small = ids["ft-reading"].textContent;
T.drawError([{round: 1, rmse: 2, epsilon_total: 1}, {round: 2, rmse: 1.5, epsilon_total: 2}], {rounds: [{rmse: 2.5}]});
const rows = ids["ft-round-table"].querySelector("tbody").kids.map(r => r.kids.map(c => c.textContent));
const legend = ids["ft-chart-error"].all().map(e => e._t).filter(Boolean);
console.log(JSON.stringify({big, small, rows, legend}));
""")
    r = json.loads(out)
    assert "cost 0.123 in R\u00B2 compared with pooling all records" in r["big"] and "simulation reference only" in r["big"]
    assert "cost little here" in r["small"] and "the extra hospital does not improve the model" in r["small"]
    assert r["rows"] == [["1", "2", "1", "2.5"], ["2", "1.5", "2", ""]]
    assert "this run" in r["legend"] and "earlier run" in r["legend"]


def test_a_hostile_dataset_name_is_escaped_in_the_page(page, monkeypatch):
    evil = '"><img src=x onerror=alert(1)>'
    monkeypatch.setattr(tr.kfl, "lineages", lambda cur, owner: [{"id": 1, "name": evil, "reads": "protected", "ready": True}])
    html = get(page)
    assert "<img src=x" not in html and "&lt;img src=x" in html


def test_the_privacy_text_is_scoped_and_carries_no_fixed_result_number():
    html = PAGE.read_text(encoding="utf-8")
    assert "pays exactly" not in html and "each pays the epsilon" not in html and "0.177" not in html
    assert "its training rows and its training updates" in html and "for each hospital's training rows and updates" in html
    assert "means, spreads and counts" in html and "held-out scores" in html
    assert "need not improve the model" in html and "a smaller hospital adds more noise" in html
    assert "for its training rows and updates" in script()
