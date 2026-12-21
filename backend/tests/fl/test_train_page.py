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


def test_a_site_too_small_to_train_on_is_its_own_state_with_its_reason_and_is_not_drawn_as_a_hospital():
    code = script()
    assert "too_small" in code and "too small to train on" in code and "s.why" in code
    assert code.count('s.status !== "left_out"') == 0 and "USABLE" in code                 # the diagram and the count take only ok / imputed sites


def test_the_privacy_text_is_scoped_and_says_the_fourth_hospital_does_not_help():
    html = PAGE.read_text(encoding="utf-8")
    assert "pays exactly" not in html and "each pays the epsilon" not in html
    assert "its training rows and its training updates" in html
    assert "means, spreads and counts" in html and "held-out scores" in html
    assert "0.177" in html and "does not improve" in html
