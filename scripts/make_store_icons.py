"""Build gamemanager/static/icons/stores.svg, the one sprite every store icon comes from.

The icons are vendored, unchanged, under vendor/icons/ (see vendor/icons/README.md for where
each came from and its licence). Each becomes a <symbol id="si-<name>"> filled with
currentColor, so the page's CSS (and so each theme) decides its colour.

Run after adding or changing an icon:  python scripts/make_store_icons.py
tests/test_store_icons.py fails if the sprite is out of date.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "icons"
OUT = ROOT / "gamemanager" / "static" / "icons" / "stores.svg"

# symbol name -> vendored file. Names are what templates ask for (gamemanager/icons.py).
ICONS = {
    # Simple Icons (CC0 1.0)
    "steam": "simple-icons/steam.svg",
    "gog": "simple-icons/gogdotcom.svg",
    "epic": "simple-icons/epicgames.svg",
    "ubi": "simple-icons/ubisoft.svg",
    "ea": "simple-icons/ea.svg",
    "psn": "simple-icons/playstation.svg",
    "humble": "simple-icons/humblebundle.svg",
    "itch": "simple-icons/itchdotio.svg",
    "linux": "simple-icons/linux.svg",
    # Bootstrap Icons (MIT): Simple Icons has no Xbox or Nintendo icons
    "xbox": "bootstrap-icons/xbox.svg",
    "switch": "bootstrap-icons/nintendo-switch.svg",
    "game": "bootstrap-icons/controller.svg",
    "all": "bootstrap-icons/collection.svg",
    "shop": "bootstrap-icons/shop.svg",
    "appearance": "bootstrap-icons/palette.svg",
    "general": "bootstrap-icons/gear.svg",
    "art": "bootstrap-icons/image.svg",
    "prices": "bootstrap-icons/tag.svg",
    "meta": "bootstrap-icons/info-circle.svg",
    "backup": "bootstrap-icons/archive.svg",
    "notify": "bootstrap-icons/bell.svg",
    "collection": "bootstrap-icons/bookmark-star.svg",
    # RetroManager's own cartridge, drawn in one colour (MIT, DeltaGemini)
    "retro": "gamemanager/retromanager.svg",
}

_VIEWBOX = re.compile(r'viewBox="([^"]+)"')
_BODY = re.compile(r"<svg\b[^>]*>(.*)</svg>", re.S)
_TITLE = re.compile(r"<title>.*?</title>", re.S)


def symbol(name: str, path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    vb = _VIEWBOX.search(text)
    body = _BODY.search(text)
    if not vb or not body:
        raise ValueError(f"{path} is not a single <svg> with a viewBox")
    inner = _TITLE.sub("", body.group(1))
    inner = " ".join(line.strip() for line in inner.splitlines() if line.strip())
    return f'<symbol id="si-{name}" viewBox="{vb.group(1)}" fill="currentColor">{inner}</symbol>'


def build() -> str:
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg">',
        "<!-- Built by scripts/make_store_icons.py from vendor/icons/. Do not edit by hand.",
        "     Simple Icons: CC0 1.0. Bootstrap Icons: MIT. Brand names and logos belong to their",
        "     owners and are used only to say which store a game is from. See LICENSES.md. -->",
    ]
    parts += [symbol(name, VENDOR / rel) for name, rel in ICONS.items()]
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build(), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(ICONS)} icons)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
