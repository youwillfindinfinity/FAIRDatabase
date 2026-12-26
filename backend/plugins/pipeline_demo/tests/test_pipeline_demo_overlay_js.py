"""Behaviour of the overlay script, run under node with a fake DOM, fetch and timers."""
import json
import re
import shutil
import subprocess

import pytest
from flask import render_template, session

from app import create_app

HARNESS = r"""
const fs = require("fs");
const script = fs.readFileSync(process.argv[2], "utf8");
const realImmediate = setImmediate;
const flush = async () => { for (let i = 0; i < 5; i++) await new Promise(r => realImmediate(r)); };

class El {
  constructor(id) {
    this.id = id; this.children = []; this.attrs = {}; this.listeners = {}; this.style = {
      props: {}, setProperty(k, v) { this.props[k] = v; }, removeProperty(k) { delete this.props[k]; } };
    this.classes = new Set(); this.offsetHeight = 40; this.offsetWidth = 0; this._text = ""; this.writes = [];
    const owner = this;
    this.classList = {
      add: c => owner.classes.add(c), remove: c => owner.classes.delete(c),
      contains: c => owner.classes.has(c),
      toggle(c, force) { const on = force === undefined ? !owner.classes.has(c) : force;
                         on ? owner.classes.add(c) : owner.classes.delete(c); return on; } };
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = v; this.writes.push(v); }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  appendChild(n) { this.children.push(n); return n; }
  insertBefore(n, ref) { const i = ref ? this.children.indexOf(ref) : this.children.length; this.children.splice(i, 0, n); return n; }
  removeChild(n) { this.children.splice(this.children.indexOf(n), 1); return n; }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { this.listeners[t] = f; }
  focus() { this.focused = true; }
}

function makeEnv() {
  const ids = ["pd-overlay", "pd-drawer", "pd-drawer-btn", "pd-drawer-close", "pd-title", "pd-briefing",
               "pd-hint", "pd-progress", "pd-pillar", "pd-toast", "pd-events", "pd-hint-btn"];
  const els = Object.fromEntries(ids.map(i => [i, new El(i)]));
  const docListeners = {};
  const nodes = {};
  const document = {
    hidden: false, body: new El("body"),
    getElementById: id => els[id] || null,
    querySelector: s => nodes[s] || null,
    createElement: () => new El("new"),
    addEventListener: (t, f) => { docListeners[t] = f; },
  };
  let now = 0, nextId = 1; const timers = new Map();
  const setTimeoutF = (fn, ms) => { timers.set(nextId, { fn, at: now + ms }); return nextId++; };
  const clearTimeoutF = id => timers.delete(id);
  const store = {};
  const sessionStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } };
  const queues = { state: [], latest: [], after: [] }; const calls = [];
  const fetchF = url => {
    calls.push(url);
    const q = queues[url.includes("latest=") ? "latest" : url.includes("after=") ? "after" : "state"];
    if (!q.length) return Promise.reject(new Error("offline"));
    const body = q.length > 1 ? q.shift() : q[0];  // the last response repeats
    if (body && body.__resp) {
      const r = body.__resp;
      return Promise.resolve({ ok: r.ok, headers: { get: () => r.type }, json: () => Promise.reject(new Error("not json")) });
    }
    return Promise.resolve({ ok: true, headers: { get: () => "application/json" }, json: () => Promise.resolve(body) });
  };
  const env = { nodes, els, document, docListeners, queues, calls, sessionStorage, fetchF, setTimeoutF, clearTimeoutF,
    async step(ms) {
      const target = now + ms;
      for (;;) {
        let next = null;
        for (const [id, t] of timers) if (t.at <= target && (!next || t.at < next[1].at)) next = [id, t];
        if (!next) break;
        now = next[1].at; timers.delete(next[0]); next[1].fn(); await flush();
      }
      now = target;
    },
    async start() {
      new Function("document", "fetch", "setTimeout", "clearTimeout", "sessionStorage", script)(
        document, fetchF, setTimeoutF, clearTimeoutF, sessionStorage);
      await flush();
    },
    toasts: () => els["pd-toast"].writes.filter(Boolean),
  };
  return env;
}

const state = (completed, slug) => ({
  active: true, story: { slug: "pfas", title: "PFAS" }, completed, missions_done: completed.length,
  missions_total: 5, badges: 0,
  current: { slug, title: "Title " + slug, pillar: "intake", pillar_label: "Intake", briefing: "b", hints: ["h1", "h2"], act: "Act 1" } });
const ev = id => ({ id, event: "e", pillar: "intake", plain: "p" + id, technical: { id } });

(async () => {
  const out = {};
  let e = makeEnv();
  e.queues.state.push(state(["a"], "b"));
  await e.start();
  out.a = { toasts: e.toasts().length, title: e.els["pd-title"].textContent };

  e = makeEnv();
  e.queues.state.push(state(["a"], "b"), state(["a", "b"], "c"));
  await e.start(); await e.step(10000);
  out.b = { toasts: e.toasts(), seen: e.sessionStorage.getItem("pd-seen-pfas") };

  e = makeEnv();
  e.queues.state.push(state([], "a"));
  e.queues.latest.push({ events: [ev(1), ev(2)] });
  e.queues.after.push({ events: [ev(2), ev(3)] });
  await e.start();
  e.els["pd-drawer-btn"].listeners.click(); await flush();
  await e.step(3000); await e.step(3000);
  out.c = { rendered: e.els["pd-events"].children.length, calls: e.calls.filter(u => u.includes("events")),
            inert: "inert" in e.els["pd-drawer"].attrs, focused: !!e.els["pd-drawer-close"].focused };

  e = makeEnv();
  e.queues.state.push(state([], "a"));
  e.queues.latest.push({ events: [ev(1), { ...ev(2), technical: { prepared: true } }] });
  await e.start();
  e.els["pd-drawer-btn"].listeners.click(); await flush();
  out.p = e.els["pd-events"].children.map(item => item.children.map(c => c.textContent));

  // a finished track: no current mission, the side guide of its act still points at its step
  const over = (track, sides) => ({ active: true, story: { slug: "pfas-fl", title: "FL", track }, completed: [],
    missions_done: 0, missions_total: 2, badges: 0, current: null, side_guides: sides });
  const sides = [{ mission: "add-site", title: "Add", steps: [{ page: "/", selector: "#go", say: "Add the site.", action: "click", value: null }] }];
  out.q = [];
  for (const [track, list] of [[true, sides], [false, []]]) {
    e = makeEnv();
    const node = new El("go"); node.getBoundingClientRect = () => ({ width: 10, height: 10, top: 1, left: 1, bottom: 11 });
    e.nodes["#go"] = node;
    e.queues.state.push(over(track, list));
    await e.start();
    out.q.push({ title: e.els["pd-title"].textContent,
                 guide: e.document.body.children.flatMap(n => [n, ...n.children]).map(n => n.textContent).filter(Boolean) });
  }

  e = makeEnv();
  e.queues.state.push(state(["a"], "b"), { active: false });
  await e.start(); await e.step(10000);
  const before = e.calls.length;
  await e.step(200000);
  out.d = { display: e.els["pd-overlay"].style.display, padding: e.document.body.style.paddingBottom,
            extraFetches: e.calls.length - before, active: e.document.body.classes.has("pd-active") };
  // a non-OK reply, then an html reply: back-off without rendering or throwing
  e = makeEnv();
  e.queues.state.push({ __resp: { ok: false, type: "text/html" } }, { __resp: { ok: true, type: "text/html" } },
                      state(["a"], "b"));
  await e.start();
  const c1 = e.calls.length;
  await e.step(10000);
  const c2 = e.calls.length;              // delay doubled to 20 s: nothing yet
  await e.step(10000);
  const c3 = e.calls.length;              // second call (html)
  out.e = { calls: [c1, c2, c3], progress: e.els["pd-progress"].writes.length,
            display: e.els["pd-overlay"].style.display };

  // only consecutive non-JSON replies count: format, http error, format -> still active
  e = makeEnv();
  const fmt = { __resp: { ok: true, type: "text/html" } }, http = { __resp: { ok: false, type: "text/html" } };
  e.queues.state.push(fmt, http, fmt, state(["a"], "b"));
  await e.start(); await e.step(20000); await e.step(40000);
  const afterThird = e.els["pd-overlay"].style.display;
  await e.step(60000);
  out.h = { afterThird, calls: e.calls.length, progress: e.els["pd-progress"].textContent };

  // hidden tab: no fetches; visible again: one refresh
  e = makeEnv();
  e.queues.state.push(state(["a"], "b"));
  await e.start();
  e.document.hidden = true; e.docListeners.visibilitychange();
  const h0 = e.calls.length;
  await e.step(200000);
  const h1 = e.calls.length;
  e.document.hidden = false; e.docListeners.visibilitychange(); await flush();
  out.f = { hiddenFetches: h1 - h0, visibleFetches: e.calls.length - h1 };

  // after active:false, one slow state check every 60 s; a new session brings the bar back
  e = makeEnv();
  e.queues.state.push(state(["a"], "b"), { active: false }, state(["a"], "b"));
  await e.start(); await e.step(10000);
  const g0 = e.calls.length;
  await e.step(59000);
  const g1 = e.calls.length;
  await e.step(1000);
  out.g = { early: g1 - g0, atSixty: e.calls.length - g0, display: e.els["pd-overlay"].style.display,
            active: e.document.body.classes.has("pd-active") };

  // toast sits just above the bar
  e = makeEnv();
  e.queues.state.push(state([], "a"));
  await e.start();
  out.i = { bottom: e.els["pd-toast"].style.bottom };
  console.log(JSON.stringify(out));
})();
"""


def _overlay_script():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_request_context("/dashboard/"):
        session["demo_session_id"] = 1
        html = render_template("pipeline_demo/_overlay.html")
    return re.findall(r"<script>(.*?)</script>", html, re.S)[-1]


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("overlay_js")
    (tmp / "overlay.js").write_text(_overlay_script(), encoding="utf-8")
    (tmp / "harness.js").write_text(HARNESS, encoding="utf-8")
    check = subprocess.run([node, "--check", str(tmp / "overlay.js")], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr
    run = subprocess.run([node, str(tmp / "harness.js"), str(tmp / "overlay.js")],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_a_prepared_event_is_labelled_in_the_drawer(results):
    newest, older = results["p"]                      # newest first
    assert "prepared for you" in newest and "prepared for you" not in older


def test_a_finished_track_points_at_its_side_mission_and_says_the_track_is_complete(results):
    track, run_through = results["q"]
    assert track["title"] == "This track is complete"
    assert "Add the site." in track["guide"] and "Side mission: Step 1 of 1" in track["guide"]
    assert run_through["title"] == "Main story complete" and run_through["guide"] == []


def test_first_state_does_not_toast(results):
    assert results["a"]["toasts"] == 0
    assert results["a"]["title"].startswith("Act 1")


def test_a_new_completed_mission_toasts_once(results):
    assert len(results["b"]["toasts"]) == 1
    assert results["b"]["toasts"] == ["1 mission completed: Title b"]
    assert json.loads(results["b"]["seen"]) == ["a", "b"]


def test_repeated_events_render_once(results):
    assert results["c"]["rendered"] == 3
    assert any("latest=50" in u for u in results["c"]["calls"])
    assert any("after=2" in u for u in results["c"]["calls"])
    assert results["c"]["inert"] is False and results["c"]["focused"] is True


def test_inactive_state_hides_the_bar_and_only_polls_slowly(results):
    d = results["d"]
    assert d["display"] == "none" and d["padding"] == "0px"
    assert d["extraFetches"] == 3 and d["active"] is False  # one slow check a minute


def test_bad_replies_back_off_without_rendering(results):
    e = results["e"]
    assert e["calls"] == [1, 1, 2]
    assert e["progress"] == 0 and e.get("display") != "none"


def test_only_consecutive_non_json_replies_deactivate(results):
    h = results["h"]
    assert h.get("afterThird") != "none"
    assert h["calls"] == 4 and h["progress"].startswith("1/")


def test_hidden_tab_does_not_poll_and_refreshes_when_visible(results):
    assert results["f"] == {"hiddenFetches": 0, "visibleFetches": 1}


def test_inactive_demo_is_rechecked_every_minute_and_comes_back(results):
    g = results["g"]
    assert g["early"] == 0 and g["atSixty"] == 1
    assert g["display"] == "" and g["active"] is True


def test_toast_sits_just_above_the_bar(results):
    assert results["i"].get("bottom") == "48px"  # bar height 40 + 8
