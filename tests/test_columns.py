"""Adjustable Library columns: widths and "Hide sources", remembered in the
browser by static/theme.js and read by static/app.css's Library grid."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "gamemanager" / "static"
THEME_JS = STATIC / "theme.js"
APP_CSS = STATIC / "app.css"
APP_JS = STATIC / "app.js"

HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const store = JSON.parse(process.argv[3]);
const events = [];
const attrs = {};
const props = {};
const document = { documentElement: {
  dataset: new Proxy(attrs, { deleteProperty(t, k) { delete t[k]; return true; } }),
  style: { setProperty: (k, v) => { props[k] = v; }, removeProperty: k => { delete props[k]; } } } };
const localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
const window = { dispatchEvent: e => events.push(e.type) };
class Event { constructor(type) { this.type = type; } }
new Function('window', 'document', 'localStorage', 'Event', src)(window, document, localStorage, Event);
const snap = () => ({ attrs: { ...attrs }, props: { ...props }, stored: store['gamemanager.columns'] || null });
const out = { onLoad: snap(), current: window.GMColumns.current(), steps: [] };
for (const step of JSON.parse(process.argv[4])) {
  if (step === 'reset') window.GMColumns.reset(); else window.GMColumns.set(step[0], step[1]);
  out.steps.push(snap());
}
out.events = events;
console.log(JSON.stringify(out));
"""

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


def run(tmp_path: Path, stored: dict, steps: list) -> dict:
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS)
    out = subprocess.run(
        ["node", str(harness), str(THEME_JS), json.dumps(stored), json.dumps(steps)],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


@needs_node
def test_nothing_stored_leaves_the_usual_layout(tmp_path):
    out = run(tmp_path, {}, [])
    assert out["onLoad"] == {"attrs": {}, "props": {}, "stored": None}
    assert out["current"] == {"hideSources": False}


@needs_node
def test_remembered_widths_are_applied_before_drawing(tmp_path):
    stored = {"gamemanager.columns": json.dumps({"sources": 240, "detail": 610, "hideSources": True})}
    out = run(tmp_path, stored, [])
    assert out["onLoad"]["props"] == {"--gm-col-sources": "240px", "--gm-detail-w": "minmax(280px, 610px)"}
    assert out["onLoad"]["attrs"] == {"sources": "hidden"}


@needs_node
def test_bad_or_extreme_values_are_ignored_or_clamped(tmp_path):
    out = run(tmp_path, {"gamemanager.columns": "{not json"}, [])
    assert out["onLoad"]["props"] == {} and out["current"] == {"hideSources": False}
    stored = {"gamemanager.columns": json.dumps({"sources": 5, "detail": 99999, "hideSources": "yes"})}
    out = run(tmp_path, stored, [])
    assert out["current"] == {"hideSources": False, "sources": 180, "detail": 1600}


@needs_node
def test_dragging_saves_only_when_let_go_and_reset_forgets_everything(tmp_path):
    out = run(
        tmp_path,
        {},
        [
            [{"sources": 222.4}, False],  # mid-drag: drawn, not saved
            [{"sources": 222.4}, True],  # let go
            [{"detail": 500}, True],
            [{"hideSources": True}, True],
            [{"detail": None}, True],  # double-click: the usual width
            "reset",
        ],
    )
    s = out["steps"]
    assert s[0]["props"] == {"--gm-col-sources": "222px"} and s[0]["stored"] is None
    assert json.loads(s[1]["stored"]) == {"hideSources": False, "sources": 222}
    assert s[2]["props"]["--gm-detail-w"] == "minmax(280px, 500px)"
    assert s[3]["attrs"] == {"sources": "hidden"}
    assert "--gm-detail-w" not in s[4]["props"] and json.loads(s[4]["stored"]) == {
        "hideSources": True,
        "sources": 222,
    }
    assert s[5] == {"attrs": {}, "props": {}, "stored": None}
    assert out["events"] == ["gamemanager:columns"] * 6


def test_library_grid_reads_the_column_variables():
    css = APP_CSS.read_text()
    # Every hard-coded Sources width in the Library grid goes through the variable
    grid_rules = re.findall(r"\.app-container[^{]*\{[^}]*grid-template-columns:[^}]*\}", css)
    assert grid_rules
    for rule in grid_rules:
        if "display: block" in rule or " .games" in rule:
            continue
        assert re.search(r"var\(--gm-(tv-)?sources-w", rule), rule
    assert "--gm-col-sources" in css and 'html[data-sources="hidden"]' in css
    assert "var(--gm-detail-w, minmax(420px" in css


def test_handles_skip_phones_and_tvs_and_use_no_inline_style_markup():
    js = APP_JS.read_text()
    assert 'role", "separator"' in js
    assert 'dataset.screen === "tv"' in js
    assert 'getComputedStyle(app).display === "grid"' in js
    # The page's CSP has no 'unsafe-inline': styles only through the CSSOM
    assert 'setAttribute("style"' not in js and "cssText" not in js


def test_appearance_offers_column_controls(client):
    page = client.get("/settings", params={"i": "appearance"}).text
    assert "Library columns" in page
    assert "data-columns-sources" in page and "data-columns-reset" in page
