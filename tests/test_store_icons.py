"""Store icons: one vendored sprite, kept up to date, with an icon for every source and
generic ones for anything unknown, drawn on every page that lists stores."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from gamemanager.icons import SHOP_FALLBACK, SOURCE_FALLBACK, SYMBOLS, shop_icon, store_icon
from gamemanager.importers import IMPORTERS, SOURCE_ORDER
from gamemanager.prices.service import STORES as PRICE_STORES

ROOT = Path(__file__).resolve().parent.parent
SPRITE = ROOT / "gamemanager" / "static" / "icons" / "stores.svg"


def _builder():
    spec = importlib.util.spec_from_file_location(
        "make_store_icons", ROOT / "scripts" / "make_store_icons.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sprite_ids() -> set[str]:
    return set(re.findall(r'<symbol id="si-([a-z0-9-]+)"', SPRITE.read_text()))


def test_sprite_is_built_from_the_vendored_icons():
    assert SPRITE.read_text() == _builder().build(), "run python scripts/make_store_icons.py"


def test_sprite_and_names_agree():
    assert sprite_ids() == set(SYMBOLS) == set(_builder().ICONS)


def test_every_vendored_icon_has_its_licence():
    builder = _builder()
    for rel in builder.ICONS.values():
        folder = (builder.VENDOR / rel).parent
        assert (builder.VENDOR / rel).is_file(), rel
        if folder.name != "gamemanager":
            assert any(p.name.startswith("LICENSE") for p in folder.iterdir()), folder
    assert (SPRITE.parent / "LICENSES.md").is_file()


def test_sprite_is_safe_and_follows_the_theme():
    text = SPRITE.read_text()
    assert "<script" not in text and "href=" not in text and "style" not in text
    # No fixed colours: every icon takes the colour of the text around it
    assert not re.search(r'fill="#|stroke="#', text)
    assert text.count('fill="currentColor"') >= len(SYMBOLS)


def test_every_source_has_its_own_icon():
    assert set(IMPORTERS) == set(SOURCE_ORDER)
    shared = {"nintendo": "switch"}  # both Nintendo sources use the Switch icon
    for key in SOURCE_ORDER:
        assert store_icon(key) == shared.get(key, key), key
    assert store_icon("someday-store") == SOURCE_FALLBACK


def test_price_shops_get_their_icons():
    for key, _label, _hint in PRICE_STORES:
        if key in ("steam", "gog", "xbox"):
            assert shop_icon(key) == key
    assert shop_icon("nintendo", "Nintendo eShop") == "switch"
    assert shop_icon("cs25", "Epic Games Store") == "epic"
    assert shop_icon("cs11", "Humble Store") == "humble"
    assert shop_icon("itad-ubisoftstore", "Ubisoft Store") == "ubi"
    assert shop_icon("cs8", "EA app") == "ea"
    assert shop_icon("cs15", "Fanatical") == SHOP_FALLBACK
    assert shop_icon("", "") == SHOP_FALLBACK


def test_pages_draw_store_icons(client):
    client.post("/sync/steam")
    client.post("/sync/retro")
    home = client.get("/").text
    assert "/static/icons/stores.svg?v=" in home
    assert "#si-steam" in home and "#si-retro" in home and "#si-all" in home
    settings = client.get("/settings?i=steam").text
    for name in ("appearance", "general", "art", "prices", "steam", "xbox", "switch", "psn"):
        assert f"#si-{name}" in settings, name
    assert "#si-steam" in client.get("/sync").text


def test_sprite_is_served_locally(client):
    r = client.get("/static/icons/stores.svg")
    assert r.status_code == 200
    assert "image/svg+xml" in r.headers["content-type"]
