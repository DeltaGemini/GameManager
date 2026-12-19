"""The UI review's fixes: no empty detail column, filled active filters that
read in every theme, visible focus rings, 44px touch targets, the wishlist
price button in the games toolbar, and a real TV mode."""

from __future__ import annotations

import re
from pathlib import Path

from .test_themes import RETROMANAGER_THEMES

STATIC = Path(__file__).resolve().parent.parent / "gamemanager" / "static"
APP_CSS = (STATIC / "app.css").read_text()
THEMES_CSS = (STATIC / "themes.css").read_text()
THEME_JS = (STATIC / "theme.js").read_text()


# ------------------------------------------------------------ theme colours
def _blocks(css: str) -> list[tuple[str, dict[str, str]]]:
    """Top-level rules that set custom properties: (selector, {--name: value})."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        props = dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body))
        if props:
            out.append((sel.strip(), props))
    return out


def theme_vars(key: str, base: str) -> dict[str, str]:
    """The custom properties a theme ends up with on <html>."""
    found: dict[str, str] = {}
    for sel, props in _blocks(THEMES_CSS):
        if " " in sel.replace(", ", ","):  # rules for elements inside the page
            continue
        applies = sel == ":root" or (sel == ':root[data-theme="light"]' and base == "light")
        for name in re.findall(r'data-palette="([\w-]+)"', sel):
            applies = applies or name == key
        for prefix in re.findall(r'data-palette\^="([\w-]+)"', sel):
            applies = applies or (key != base and key.startswith(prefix))
        if applies:
            found.update(props)
    return found


def _rgb(value: str, vars_: dict[str, str]) -> tuple[int, int, int]:
    value = value.strip()
    m = re.fullmatch(r"var\((--[\w-]+)\)", value)
    if m:
        return _rgb(vars_[m.group(1)], vars_)
    m = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", value)
    assert m, value
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    def lum(c):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

        r, g, b_ = (ch(x) for x in c)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_active_filter_lettering_reads_on_the_accent_in_every_theme():
    for key, base in RETROMANAGER_THEMES:
        v = theme_vars(key, base)
        assert "--on-accent" in v, key
        ratio = _contrast(_rgb(v["--on-accent"], v), _rgb(v["--accent-pink"], v))
        assert ratio >= 4.5, f"{key}: {ratio:.2f}"


def test_focus_ring_stands_out_from_the_page_in_every_theme():
    for key, base in RETROMANAGER_THEMES:
        v = theme_vars(key, base)
        ring = _rgb(v["--focus-ring"], v)
        page = _rgb(v["--bg-primary"], v)
        assert _contrast(ring, page) >= 3, key


def test_chosen_filter_is_filled_and_ticked():
    assert re.search(r"\.gd-chip\.on \{[^}]*background: var\(--accent-pink\)", APP_CSS)
    assert re.search(r"\.gd-chip\.on::before \{ content: '✓'", APP_CSS)


def test_focus_rings_are_never_switched_off():
    assert re.search(r"^:focus-visible \{ outline: 3px solid var\(--focus-ring", APP_CSS, re.M)
    # Fields used to set "outline: none" and only change their border colour
    assert re.search(r":is\(input, select, textarea, \.filter-input\):focus-visible \{ outline: 3px", APP_CSS)
    for css in (APP_CSS, THEMES_CSS):
        for sel, body in re.findall(r"([^{}]*:focus[^{}]*)\{([^{}]*)\}", css):
            if "outline: none" in body or "outline:none" in body:
                # only allowed where something else draws the ring
                assert "cover-tile" in sel and "box-shadow" in css.split(sel, 1)[1][:400], sel


def test_touch_screens_get_44px_controls():
    coarse = "".join(re.findall(r"@media \(pointer: coarse\) \{(.*?)\n\}", APP_CSS, re.S))
    for needle in (".gd-chip", ".view-switch a", ".btn", ".filter-input", "select", ".rm-btn", ".rm-nav a"):
        assert needle in coarse, needle
    narrow = re.search(r"@media \(max-width: 640px\) \{(.*?)\n\}", APP_CSS, re.S).group(1)
    assert "min-width: 44px" in narrow


# ------------------------------------------------------------- the library
def test_no_empty_detail_column_until_a_game_is_chosen(client):
    client.post("/sync/steam")
    page = client.get("/").text
    assert 'class="app-container"' in page  # no has-detail
    assert ".app-container:not(.has-detail) .detail-panel { display: none; }" in APP_CSS
    game = re.search(r'href="(/\?game=\d+)"', page).group(1)
    assert "has-detail" in client.get(game).text


def test_wishlist_price_button_sits_in_the_games_toolbar(client):
    client.post("/sync/steam")
    page = client.get("/", params={"own": "all"}).text
    toolbar = re.search(r'<form class="game-list-toolbar".*?</form>', page, re.S).group(0)
    assert 'form="wish-prices"' in toolbar and "Check wishlist prices" in toolbar
    assert re.search(r'<form id="wish-prices" method="post" action="/prices/wishlist" hidden>', page)
    subbar = re.search(r'<div class="rm-subbar.*?</div>', page, re.S).group(0)
    assert "Check wishlist prices" not in subbar
    # Owned only: no button, no form
    owned = client.get("/").text
    assert "wish-prices" not in owned


# ----------------------------------------------------------------- TV mode
def test_screen_size_choices_and_tv_rules():
    assert "window.GMScreen" in THEME_JS
    keys = re.findall(r"\{ key: '(\w+)', label: '[^']+', hint:", THEME_JS)
    assert keys == ["auto", "desktop", "tv"]
    assert "gamemanager.screen" in THEME_JS
    assert re.search(r'html\[data-screen="tv"\] \{ font-size: max\(15px, 1\.25vw\)', APP_CSS)
    assert APP_CSS.count('html[data-screen="tv"]') > 20


def test_tv_browsers_are_recognised():
    pattern = re.search(r"const TV_AGENT = /(.*)/i;", THEME_JS).group(1)
    tv = re.compile(pattern, re.I)
    for ua in [
        "Mozilla/5.0 (SMART-TV; Linux; Tizen 6.0) AppleWebKit/537.36 SamsungBrowser/4.0 TV Safari/537.36",
        "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 Chrome/94.0 Safari/537.36",
        "Mozilla/5.0 (Linux; Android 9; AFTMM Build/PS7633) AppleWebKit/537.36 Silk/120.3 like Chrome",
        "Mozilla/5.0 (Linux; Android 12; BRAVIA 4K UR3) AppleWebKit/537.36 Chrome/112.0 Safari/537.36",
    ]:
        assert tv.search(ua), ua
    for ua in [
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
        "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    ]:
        assert not tv.search(ua), ua


def test_appearance_offers_screen_size(client):
    page = client.get("/settings", params={"i": "appearance"}).text
    assert "data-screen-picker" in page and "Screen size" in page
    assert 'style="' not in page  # CSP: no inline style attributes
