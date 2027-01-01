"""The colour themes: the same list as RetroManager's, each one styled, and the
choice applied and remembered by static/theme.js."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "gamemanager" / "static"
THEME_JS = STATIC / "theme.js"
THEMES_CSS = STATIC / "themes.css"

# RetroManager's themes, in its menu's order: (key, base)
RETROMANAGER_THEMES = [
    ("dark", "dark"),
    ("light", "light"),
    ("black", "dark"),
    ("slate", "dark"),
    ("terminal", "dark"),
    ("sepia", "light"),
    ("switch", "dark"),
    ("switch-light", "light"),
    ("panels", "dark"),
    ("panels-blue", "dark"),
    ("bridge-1960s", "dark"),
    ("vaporwave", "dark"),
    ("eva-original", "dark"),
    ("eva-modern", "dark"),
    ("eva-mono", "dark"),
]


def declared_themes() -> list[tuple[str, str]]:
    src = THEME_JS.read_text()
    return re.findall(r"\{ key: '([a-z0-9-]+)', label: '[^']+', base: '(dark|light)'", src)


def test_same_themes_as_retromanager():
    assert declared_themes() == RETROMANAGER_THEMES


def test_every_extra_theme_has_a_palette():
    css = THEMES_CSS.read_text()
    for key, base in declared_themes():
        if key == base:
            assert (':root[data-theme="light"]' if key == "light" else ":root {") in css
        else:
            assert f'html:root[data-palette="{key}"]' in css, key


def test_theme_fonts_are_shipped_with_their_licences():
    css = THEMES_CSS.read_text()
    fonts = re.findall(r"url\('/static/(themes/[^']+)'\)", css)
    assert fonts
    for rel in fonts:
        assert (STATIC / rel).is_file(), rel
    for folder in {Path(rel).parent for rel in fonts if rel.endswith(".ttf")}:
        assert any(p.name.endswith("OFL.txt") for p in (STATIC / folder).iterdir()), folder


def test_pages_load_theme_before_styles_and_offer_the_picker(client):
    for path in ["/", "/check", "/duplicates", "/sync", "/settings"]:
        html = client.get(path).text
        head = html.split("</head>", 1)[0]
        assert head.index('src="/static/theme.js"') < head.index('href="/static/themes.css"'), path
        assert "data-theme-menu" in html and 'aria-haspopup="menu"' in html, path
    assert "data-theme-picker" in client.get("/settings").text


def test_theme_files_are_served(client):
    for path in ["/static/theme.js", "/static/themes.css", "/static/app.js"]:
        assert client.get(path).status_code == 200, path


# theme.js run in Node against a stand-in for the page, for how a choice is
# applied and remembered
HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const store = JSON.parse(process.argv[3]);
const events = [];
const attrs = {};
const document = { documentElement: { dataset: new Proxy(attrs, {
  deleteProperty(t, k) { delete t[k]; return true; } }),
  style: { setProperty() {}, removeProperty() {} } } };
const localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
const window = { dispatchEvent: e => events.push(e.type) };
class Event { constructor(type) { this.type = type; } }
new Function('window', 'document', 'localStorage', 'Event', src)(window, document, localStorage, Event);
const out = { onLoad: { ...attrs }, current: window.GMTheme.current().key, steps: [] };
for (const key of JSON.parse(process.argv[4])) {
  const t = window.GMTheme.set(key);
  out.steps.push({ asked: key, got: t.key, attrs: { ...attrs }, stored: store['gamemanager.theme'] });
}
out.events = events;
console.log(JSON.stringify(out));
"""

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


def run_theme_js(tmp_path: Path, stored: dict, choose: list[str]) -> dict:
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS)
    out = subprocess.run(
        ["node", str(harness), str(THEME_JS), json.dumps(stored), json.dumps(choose)],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


@needs_node
def test_default_is_midnight(tmp_path):
    out = run_theme_js(tmp_path, {}, [])
    assert out["current"] == "dark" and out["onLoad"] == {}


@needs_node
def test_choosing_a_theme_sets_base_and_palette_and_remembers_it(tmp_path):
    out = run_theme_js(tmp_path, {}, ["slate", "sepia", "light", "dark", "bridge-1960s"])
    steps = {s["asked"]: s for s in out["steps"]}
    assert steps["slate"]["attrs"] == {"palette": "slate"}
    assert steps["sepia"]["attrs"] == {"theme": "light", "palette": "sepia"}
    assert steps["light"]["attrs"] == {"theme": "light"}
    assert steps["dark"]["attrs"] == {}
    assert steps["bridge-1960s"]["attrs"] == {"palette": "bridge-1960s"}
    assert [s["stored"] for s in out["steps"]] == ["slate", "sepia", "light", "dark", "bridge-1960s"]
    assert out["events"] == ["gamemanager:theme"] * 5


@needs_node
def test_remembered_theme_is_applied_on_load(tmp_path):
    out = run_theme_js(tmp_path, {"gamemanager.theme": "switch-light"}, [])
    assert out["current"] == "switch-light"
    assert out["onLoad"] == {"theme": "light", "palette": "switch-light"}


@needs_node
def test_unknown_theme_falls_back_to_midnight(tmp_path):
    out = run_theme_js(tmp_path, {"gamemanager.theme": "no-such-theme"}, ["also-not-a-theme"])
    assert out["current"] == "dark" and out["onLoad"] == {}
    assert out["steps"][0]["got"] == "dark" and out["steps"][0]["stored"] == "dark"
