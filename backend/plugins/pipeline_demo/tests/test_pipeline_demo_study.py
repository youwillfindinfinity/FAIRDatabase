"""The optional usage recording: off by default, only fixed labels accepted, one file per shared recording."""
import csv
import json
import re
import shutil
import subprocess
import time

import pytest

from plugins.pipeline_demo import study
from plugins.pipeline_demo.tests.test_pipeline_demo_review import client  # noqa: F401 — the no-database client

CODE = "ABCD2345"


def rec(rows=None, **info):
    base = {"recording": CODE, "consent_version": "0.2", "demo_version": "abc", "people": "1", "publish": "yes"}
    return {"info": {**base, **info}, "rows": rows or [
        [0, "/demo/study", "start", "", "", ""], [3, "/demo/board", "page", "", "", "arrows on"],
        [5, "/demo/board", "track", "", "", "pfas-intake"], [5, "/demo/board", "click", "load-data", "load-data", "button"],
        [9, "/demo/board", "hint", "", "load-data", "1"], [10, "/demo/board", "hint", "", "load-data", "1"],
        [20, "/demo/board", "mission_done", "", "load-data", "load-data"],
        [30, "/demo/board", "hidden", "", "find-identifiers", ""], [90, "/demo/board", "visible", "", "find-identifiers", ""],
        [100, "/demo/board", "error", "", "find-identifiers", "404"], [110, "/demo/study", "stop", "", "find-identifiers", "stuck"]]}


@pytest.fixture
def on(client, monkeypatch, tmp_path):  # noqa: F811
    folder = tmp_path / "shared"
    monkeypatch.setenv("FAIRDB_STUDY_DIR", str(folder))
    monkeypatch.setenv("FAIRDB_STUDY_VERSION", "0.2")
    return client, folder


def test_everything_is_off_without_a_folder(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FAIRDB_STUDY_DIR", raising=False)
    monkeypatch.delenv("FAIRDB_STUDY_VERSION", raising=False)
    assert client.get("/demo/study").status_code == 404
    assert client.post("/demo/study/share", json=rec()).status_code == 404
    html = client.get("/demo/stories").get_data(as_text=True)
    assert "pd-study" not in html and "/demo/study" not in html


def test_the_page_offers_recording_without_preticked_boxes(on):
    html = on[0].get("/demo/study").get_data(as_text=True)
    assert "version 0.2" in html and 'id="st-begin" disabled' in html
    boxes = re.findall(r'<input type="checkbox"[^>]*>', html)
    assert len(boxes) == 4 and not [b for b in boxes if "checked" in b]
    assert "/demo/study" in on[0].get("/demo/stories").get_data(as_text=True)


def test_a_shared_recording_becomes_one_private_file_without_time_or_account(on):
    c, folder = on
    with c.session_transaction() as s:
        user = s["user"]
    assert c.post("/demo/study/share", json=rec()).get_json() == {"shared": CODE}
    path = folder / f"usage_{CODE}.csv"
    text = path.read_text()
    assert user not in text and "c@test.com" not in text and not re.search(r"20\d\d-\d\d|\d\d:\d\d", text)
    lines = list(csv.reader(text.splitlines()))
    assert tuple(lines[0]) == study.COLUMNS and ["", "", "info", "publish", "", "yes"] in lines and len(lines) == 1 + 5 + 11
    assert time.localtime(path.stat().st_mtime)[3:6] == (0, 0, 0)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    again = c.post("/demo/study/share", json=rec(people="2"))
    assert again.status_code == 400 and "already shared" in again.get_json()["error"] and path.read_text() == text


@pytest.mark.parametrize("row", [
    [1, "/demo/board", "click", "Anna Jansen", "", "button"], [1, "/demo/board", "click", "col-12", "", "button"],
    [1, "/standardise/7/map", "click", "", "", "button"], [1, "/demo/board", "typed", "", "", "hello"],
    [1, "/demo/board", "change", "", "", "1984-02-03"], [1, "/demo/board", "message", "", "", "Loaded 3"],
    [1.5, "/demo/board", "click", "", "", "button"], [True, "/demo/board", "click", "", "", "button"],
    [-1, "/demo/board", "click", "", "", "button"], [1, "/demo/board", "click", "", "=cmd", "button"],
    [1, "/demo/board", "click", "", "", "button\n"], [1, "/demo/board", "click", "", "", "button", "extra"]])
def test_anything_but_our_own_labels_is_refused_and_nothing_is_stored(on, row):
    c, folder = on
    answer = c.post("/demo/study/share", json=rec(rows=[row]))
    assert answer.status_code == 400 and not list(folder.glob("*"))


@pytest.mark.parametrize("payload", [None, [], {}, {"info": {}, "rows": []}, rec(recording="../../x"), rec(people="7"),
                                     rec(publish="maybe"), {**rec(), "user": "x"}, rec(rows=[[5, "/demo/board", "hidden", "", "", ""],
                                                                                          [4, "/demo/board", "visible", "", "", ""]])])
def test_a_malformed_recording_is_refused(on, payload):
    c, folder = on
    assert c.post("/demo/study/share", json=payload).status_code == 400 and not list(folder.glob("*"))


@pytest.mark.parametrize("item", ["hba-c", "diagnosis", "mother-name", "pd-diagnosis", "pd-track-my-study"])
def test_a_label_that_is_not_in_our_own_pages_is_refused(on, item):
    c, folder = on
    assert c.post("/demo/study/share", json=rec(rows=[[1, "/demo/board", "click", item, "", "button"]])).status_code == 400
    assert not list(folder.glob("*"))
    for ours in ("load-data", "pd-hint-btn", "pd-track-pfas-intake"):
        with c.application.app_context():
            assert ours in study.known_items()


def test_no_template_builds_a_recorded_label_from_data(client):  # noqa: F811
    """People may use their own data: a label like data-guide="{{ column }}" would put a column name in the recording."""
    env, built = client.application.jinja_env, set()
    for name in env.list_templates(filter_func=lambda n: n.endswith(".html")):
        source = env.loader.get_source(env, name)[0]
        assert not re.search(r"""data-guide\s*=\s*["']?[^"'>]*\{|["']data-guide["']\s*,""", source), name
        built |= set(re.findall(r'id="((?:pd|ft)-[^"]*\{[^"]*)"', source))
    assert built and all(re.fullmatch(r"pd-(world|track|title)-\{\{ (card|world\.run)\.story\.slug \}\}", x) for x in built), built


def test_the_promise_about_own_data_is_on_every_screen_of_the_study(on, monkeypatch):
    c = on[0]
    page = " ".join(c.get("/demo/study").get_data(as_text=True).split())
    assert "Your own data is never in the recording" in page and "no file names, no column names, no values and no results" in page
    assert "none of it is here" in page and "Recording your clicks, never your data" in page
    assert "The study team does not receive it" in page and "shared server" not in page
    assert "we do not know which name belongs to a key" in page and "link your answers to your clicks" in page
    assert "never the data you bring" in c.get("/demo/stories").get_data(as_text=True)
    monkeypatch.setenv("FAIRDB_DEMO_MODE", "hosted")
    page = " ".join(c.get("/demo/study").get_data(as_text=True).split())
    assert "do not upload data about real people" in page and "Where your data is" not in page


def test_on_ones_own_computer_the_file_can_only_be_downloaded(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FAIRDB_STUDY_DIR", raising=False)
    monkeypatch.setenv("FAIRDB_STUDY_VERSION", "0.3")
    page = client.get("/demo/study").get_data(as_text=True)
    assert 'id="st-share"' not in page and 'id="st-download"' in page and "not sent from this computer" in page
    assert client.post("/demo/study/share", json=rec()).status_code == 404


def test_page_names_have_no_ids(on):
    app = on[0].application
    with app.test_request_context("/standardise/123/map"):
        assert study.page_label() == "/standardise/*/map"
    with app.test_request_context("/fair/id/fairdb:ABC"):
        assert study.page_label() == "/fair/id/*"


def test_visible_time_hints_and_completion_per_mission():
    got = study.summarise([tuple(r) for r in rec()["rows"]])
    assert got["load-data"] == {"visible_seconds": 25, "longest_pause": 10, "clicks": 1, "hints": 1, "messages": 0,
                                "errors": 0, "completed": "yes"}
    assert got["find-identifiers"] == {"visible_seconds": 20, "longest_pause": 10, "clicks": 0, "hints": 0, "messages": 0,
                                       "errors": 1, "completed": "no"}


def test_collect_drops_the_codes_and_what_may_not_be_published(on, tmp_path):
    c, folder = on
    for code, publish in (("AAAA2222", "yes"), ("BBBB3333", "no"), ("CCCC4444", "yes")):
        assert c.post("/demo/study/share", json=rec(recording=code, publish=publish)).status_code == 200
    (folder / "usage_broken.csv").write_text("x")
    with c.application.app_context():
        counts = study.collect(folder, tmp_path / "out")
        everything = study.collect(folder, tmp_path / "all", publishable_only=False)
    assert dict(counts) == {"recordings": 2, "not_for_publication": 1, "unreadable": 1}
    text = "".join((tmp_path / "out" / n).read_text() for n in ("events.csv", "missions.csv", "recordings.csv"))
    assert "AAAA" not in text and "BBBB" not in text and "CCCC" not in text and "R001" in text and "R002" in text
    linked = dict(csv.reader((tmp_path / "out" / "keys.csv").read_text().splitlines()[1:]))
    assert linked.pop("withheld") == "BBBB3333"
    assert set(linked) == {"R001", "R002"} and set(linked.values()) == {"AAAA2222", "CCCC4444"}
    assert everything["recordings"] == 3


BROWSER = r"""
const fs = require("fs"); const script = fs.readFileSync(process.argv[2], "utf8");
const store = {}, on = {}; let now = 1000000, status = 200;
const el = (tag, attrs, parent) => ({ tagName: tag, id: attrs.id || "", type: attrs.type || "", value: attrs.value, textContent: attrs.text || "",
  hidden: false, parentNode: parent || null, getAttribute: k => attrs[k] || null, closest: () => null });
const bar = { hidden: true }, alertBox = el("DIV", { text: "Anna Jansen could not be loaded" });
const document = { hidden: false, getElementById: () => bar, addEventListener: (t, f) => { on[t] = f; }, querySelectorAll: () => [alertBox] };
const window = { fetch: () => Promise.resolve({ status }) };
const localStorage = { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = v; }, removeItem: k => { delete store[k]; } };
const sessionStorage = { getItem: () => "1" };
const D = { now: () => now };
const run = s => new Function("window", "document", "localStorage", "sessionStorage", "Date", "crypto", s)(window, document, localStorage, sessionStorage, D, require("crypto").webcrypto);
(async () => {
  run(script);
  on.click({ target: el("BUTTON", { id: "pd-hint-btn" }) });
  const before = Object.keys(store).length;                        // nothing before consent
  window.pdStudy.begin("2", "0.2", "abc");
  now += 4000; on["pd:state"]({ detail: { active: true, story: { slug: "pfas-intake" }, completed: [], current: { slug: "load-data" } } });
  now += 1000; on.click({ target: el("SPAN", { text: "secret" }, el("BUTTON", { "data-guide": "load-data" })) });
  on.click({ target: el("A", { id: "pd-Anna", text: "Anna" }) });
  on.change({ target: el("INPUT", { type: "text", value: "Anna Jansen", name: "mother_name" }) });
  on["pd:hint"]({ detail: 2 });
  on.DOMContentLoaded({});
  status = 404; await window.fetch("/x/7");
  now += 5000; on["pd:state"]({ detail: { active: true, story: { slug: "pfas-intake" }, completed: ["load-data"], current: { slug: "find-identifiers" } } });
  document.hidden = true; on.visibilitychange(); document.hidden = false; now += 60000; on.visibilitychange();
  window.pdStudy.stop("time_up"); on.click({ target: el("BUTTON", {}) });
  const r = window.pdStudy.get(), out = { before, info: window.pdStudy.info("yes"), rows: r.rows, raw: store["pd-study"], keys: window.pdStudy.keys() };
  run(script.replace("TOKEN = \"tok\"", "TOKEN = \"other\""));       // the next person on this device
  out.next = window.pdStudy.get();
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_browser_side_records_labels_only_and_the_server_accepts_it(on, tmp_path, monkeypatch):
    c, folder = on
    monkeypatch.setattr(study, "token", lambda: "tok")
    html = c.get("/demo/stories").get_data(as_text=True)
    script = next(s for s in re.findall(r"<script>(.*?)</script>", html, re.S) if '"pd-study"' in s)
    (tmp_path / "s.js").write_text(script)
    (tmp_path / "h.js").write_text(BROWSER)
    run = subprocess.run(["node", str(tmp_path / "h.js"), str(tmp_path / "s.js")], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["before"] == 0 and got["next"] is None
    code = got["info"]["recording"]
    assert got["keys"] == f"{code}-1, {code}-2"                     # one key per person at the device
    assert "Anna" not in got["raw"] and "secret" not in got["raw"] and "mother" not in got["raw"] and "pd-Anna" not in got["raw"]
    assert [r[2:] for r in got["rows"]] == [
        ["start", "", "", ""], ["track", "", "load-data", "pfas-intake"], ["click", "load-data", "load-data", "button"],
        ["click", "", "load-data", "link"], ["change", "", "load-data", "text"], ["hint", "", "load-data", "2"],
        ["message", "", "load-data", ""], ["error", "", "load-data", "404"], ["mission_done", "", "load-data", "load-data"],
        ["hidden", "", "find-identifiers", ""], ["visible", "", "find-identifiers", ""], ["stop", "", "find-identifiers", "time_up"]]
    assert [r[0] for r in got["rows"]] == [0, 4, 5, 5, 5, 5, 5, 5, 10, 10, 70, 70]
    assert c.post("/demo/study/share", json={"info": got["info"], "rows": got["rows"]}).status_code == 200
    assert len(list(folder.glob("usage_*.csv"))) == 1
