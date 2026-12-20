"""Which icon in static/icons/stores.svg stands for a source or a shop.

The sprite is built by scripts/make_store_icons.py. Templates draw an icon with the
``icon()`` macro in _macros.html, which asks ``store_icon()`` or ``shop_icon()`` for its name.
"""

from __future__ import annotations

import re

# Symbols in the sprite (kept in step with scripts/make_store_icons.py by a test).
SYMBOLS = frozenset(
    {
        "steam", "gog", "epic", "ubi", "ea", "psn", "humble", "itch", "xbox", "switch",
        "game", "all", "shop", "appearance", "general", "art", "prices", "meta", "retro", "backup", "notify", "collection", "linux",
    }
)  # fmt: skip

SOURCE_FALLBACK = "game"  # a source with no icon of its own
SHOP_FALLBACK = "shop"  # a shop with no icon of its own

# Library sources (importer keys) whose icon has another name.
_SOURCE_ALIASES = {"nintendo": "switch", "playstation": "psn", "ubisoft": "ubi"}

# Shops as the price sites name them, squashed to lower-case letters and digits.
_SHOP_NAMES = {
    "steam": "steam",
    "gog": "gog",
    "gogcom": "gog",
    "epic": "epic",
    "epicgames": "epic",
    "epicgamesstore": "epic",
    "ubisoft": "ubi",
    "ubisoftstore": "ubi",
    "ubisoftconnect": "ubi",
    "ea": "ea",
    "eaapp": "ea",
    "origin": "ea",
    "humble": "humble",
    "humblestore": "humble",
    "humblebundle": "humble",
    "itchio": "itch",
    "nintendo": "switch",
    "nintendoeshop": "switch",
    "xbox": "xbox",
    "xboxstore": "xbox",
    "microsoftstore": "xbox",
    "playstation": "psn",
    "playstationstore": "psn",
    "psn": "psn",
}


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def store_icon(key: str) -> str:
    """The icon for a Library source (steam, gog, psn, retro, ...); a game pad if it has none."""
    k = _SOURCE_ALIASES.get(key, key)
    return k if k in SYMBOLS else SOURCE_FALLBACK


def shop_icon(key: str = "", label: str = "") -> str:
    """The icon for a shop in a price row, by its key (steam, gog, nintendo, xbox) or its name."""
    for text in (key, label):
        name = _SHOP_NAMES.get(_squash(text))
        if name:
            return name
    return SHOP_FALLBACK
