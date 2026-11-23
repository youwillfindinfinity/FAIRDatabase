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
  const document = {
    hidden: false, body: new El("body"),
    getElementById: id => els[id] || null,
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
    return Promise.resolve({ ok: true, headers: { get: () => "application/json" }, json: () => Promise.resolve(body) });
  };
  const env = { els, document, docListeners, queues, calls, sessionStorage, fetchF, setTimeoutF, clearTimeoutF,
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
  e.queues.state.push(state(["a"], "b"), { active: false });
  await e.start(); await e.step(10000);
  const before = e.calls.length;
  await e.step(200000);
  out.d = { display: e.els["pd-overlay"].style.display, padding: e.document.body.style.paddingBottom,
            extraFetches: e.calls.length - before, active: e.document.body.classes.has("pd-active") };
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


def test_first_state_does_not_toast(results):
    assert results["a"]["toasts"] == 0
    assert results["a"]["title"].startswith("Act 1")


def test_a_new_completed_mission_toasts_once(results):
    assert len(results["b"]["toasts"]) == 1
    assert results["b"]["toasts"][0].startswith("Mission complete")
    assert json.loads(results["b"]["seen"]) == ["a", "b"]


def test_repeated_events_render_once(results):
    assert results["c"]["rendered"] == 3
    assert any("latest=50" in u for u in results["c"]["calls"])
    assert any("after=2" in u for u in results["c"]["calls"])
    assert results["c"]["inert"] is False and results["c"]["focused"] is True


def test_inactive_state_hides_the_bar_and_stops_polling(results):
    d = results["d"]
    assert d["display"] == "none" and d["padding"] == "0px"
    assert d["extraFetches"] == 0 and d["active"] is False
