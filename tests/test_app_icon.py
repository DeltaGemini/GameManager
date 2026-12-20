"""GameManager's own icon: drawn by scripts/make_icon.py, kept up to date, and on every page."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "gamemanager" / "static" / "app-icons"


def _builder():
    spec = importlib.util.spec_from_file_location("make_icon", ROOT / "scripts" / "make_icon.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_icons_are_up_to_date():
    builder = _builder()
    assert (ICONS / "icon.svg").read_text() == builder.icon(), "run python scripts/make_icon.py"
    assert (ICONS / "favicon.svg").read_text() == builder.tab_icon(), "run python scripts/make_icon.py"


def test_header_logo_is_the_controller_with_gm(client):
    """The header shows the icon's controller and GM, not the old pixel mark that read as a skull."""
    header = client.get("/").text.split('class="rm-brand"')[1].split("</a>")[0]
    assert _builder().header_logo() in header
    assert 'viewBox="0 0 16 16"' not in header


def test_header_logo_takes_the_themes_colours():
    css = (ROOT / "gamemanager" / "static" / "app.css").read_text()
    assert ".rm-brand .logo-fg { fill: var(--accent-pink); }" in css
    assert ".rm-brand .logo-bg { fill: var(--bg-secondary); }" in css


def test_every_size_is_there():
    for name in ("icon-192.png", "icon-512.png", "apple-touch-icon.png", "favicon.ico"):
        assert (ICONS / name).stat().st_size > 0, name


def test_pages_link_the_icon(client):
    head = client.get("/").text.split("</head>")[0]
    for href in (
        "/favicon.ico",
        "/static/app-icons/favicon.svg",
        "/static/app-icons/apple-touch-icon.png",
        "/manifest.webmanifest",
    ):
        assert f'href="{href}"' in head


def test_icon_files_are_served(client):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/x-icon"
    assert r.content == (ICONS / "favicon.ico").read_bytes()
    for path in ("/static/app-icons/favicon.svg", "/static/app-icons/apple-touch-icon.png"):
        assert client.get(path).status_code == 200, path


def test_manifest_points_at_real_icons(client):
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    data = r.json()
    assert data["name"] == "GameManager" and data["start_url"] == "/"
    for entry in data["icons"]:
        assert client.get(entry["src"]).status_code == 200, entry["src"]
