"""What each store offers for a game: picture addresses and details.

These only read answers; the requests are made by ``service`` (Steam, GOG) or by
the importers, which already fetch the data (Steam's GetItems, Epic's catalog).
All of these endpoints are unofficial: if one changes, its pictures are taken
from the next source instead.

Picture addresses are kept as ``{kind: url}`` where kind is cover, hero, logo,
header or screenshot_<n>.
"""

from __future__ import annotations

import html
import re
from typing import Any

STEAM_ASSETS = "https://shared.akamai.steamstatic.com/store_item_assets/"
STEAM_APPDETAILS = "https://store.steampowered.com/api/appdetails"
GOG_GAME = "https://api.gog.com/v2/games/{id}"
MAX_SCREENSHOTS = 4
MAX_DESCRIPTION = 1200

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_YEAR = re.compile(r"\b(19[5-9]\d|20\d\d)\b")


def split_kind(key: str) -> tuple[str, int]:
    """'screenshot_2' -> ('screenshot', 2); 'cover' -> ('cover', 0)."""
    kind, _, n = key.partition("_")
    return kind, int(n) if n.isdigit() else 0


def plain(text: Any, limit: int = MAX_DESCRIPTION) -> str | None:
    """Store HTML as one paragraph of plain text."""
    if not isinstance(text, str):
        return None
    text = re.sub(r"(?i)<br\s*/?>|</p>", " ", text)
    text = _SPACE.sub(" ", html.unescape(_TAG.sub("", text))).strip()
    if not text:
        return None
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


def year_of(text: Any) -> int | None:
    m = _YEAR.search(str(text or ""))
    return int(m.group(1)) if m else None


# ----------------------------------------------------------------- Steam
def steam_images(appid: Any, assets: Any) -> dict[str, str]:
    """Picture addresses from IStoreBrowseService/GetItems' ``assets``.

    Newer games keep their art under changing folders that only this lists.
    The logo isn't listed but sits at a fixed name for most games."""
    appid = str(appid)
    if not appid.isdigit():
        return {}
    assets = assets if isinstance(assets, dict) else {}
    fmt = str(assets.get("asset_url_format") or f"steam/apps/{appid}/${{FILENAME}}")
    out: dict[str, str] = {}
    for kind, names in (
        # (older games' library_capsule is only 300x450, so the 2x comes first)
        ("cover", ("library_capsule_2x", "library_capsule")),
        ("hero", ("library_hero", "library_hero_2x")),
        ("header", ("header_2x", "header")),
    ):
        name = next((assets[n] for n in names if isinstance(assets.get(n), str) and assets[n]), None)
        if name:
            out[kind] = STEAM_ASSETS + fmt.replace("${FILENAME}", name)
    out["logo"] = f"{STEAM_ASSETS}steam/apps/{appid}/logo.png"
    return out


def steam_details(data: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """(details, screenshots) from one app's store/api/appdetails ``data``."""
    if not isinstance(data, dict):
        return {}, {}
    genres = [g.get("description") for g in data.get("genres") or [] if isinstance(g, dict)]
    details = {
        "description": plain(data.get("short_description")),
        "genre": ", ".join(g for g in genres if g)[:120] or None,
        "developer": ", ".join(d for d in data.get("developers") or [] if isinstance(d, str))[:120] or None,
        "year": year_of((data.get("release_date") or {}).get("date")),
    }
    shots: dict[str, str] = {}
    for i, shot in enumerate((data.get("screenshots") or [])[:MAX_SCREENSHOTS], start=1):
        if isinstance(shot, dict) and isinstance(shot.get("path_full"), str):
            shots[f"screenshot_{i}"] = shot["path_full"]
    if isinstance(data.get("header_image"), str) and data["header_image"]:
        shots["header"] = data["header_image"]
    return details, shots


# ------------------------------------------------------------------- GOG
def _href(links: Any, name: str) -> str | None:
    value = (links or {}).get(name) if isinstance(links, dict) else None
    href = value.get("href") if isinstance(value, dict) else None
    return href if isinstance(href, str) and href else None


def gog_details(data: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """(details, pictures) from api.gog.com/v2/games/<id>."""
    if not isinstance(data, dict):
        return {}, {}
    links = data.get("_links") or {}
    embedded = data.get("_embedded") or {}
    pictures: dict[str, str] = {}
    for kind, name in (
        ("cover", "boxArtImage"),
        ("hero", "galaxyBackgroundImage"),
        ("logo", "logo"),
    ):
        href = _href(links, name)
        if href:
            pictures[kind] = href
    cover = pictures.get("cover", "")
    if re.fullmatch(r"https://images[-0-9]*\.gog-statics\.com/[0-9a-f]+\.(jpg|png)", cover):
        # The plain box art is 171x241; Galaxy's vertical cover of it is twice that.
        pictures["cover"] = re.sub(r"\.(jpg|png)$", r"_glx_vertical_cover.\1", cover)
    if "hero" not in pictures and _href(links, "backgroundImage"):
        pictures["hero"] = _href(links, "backgroundImage")
    n = 0
    for shot in embedded.get("screenshots") or []:
        href = _href((shot or {}).get("_links"), "self")
        if href and "{formatter}" in href and n < MAX_SCREENSHOTS:
            n += 1
            pictures[f"screenshot_{n}"] = href.replace("{formatter}", "1600")
    tags = sorted(
        (t for t in embedded.get("tags") or [] if isinstance(t, dict) and t.get("name")),
        key=lambda t: t.get("level") or 99,
    )
    developers = [d.get("name") for d in embedded.get("developers") or [] if isinstance(d, dict)]
    product = embedded.get("product") or {}
    details = {
        "description": plain(data.get("description") or data.get("overview")),
        "genre": ", ".join(t["name"] for t in tags[:3]) or None,
        "developer": ", ".join(d for d in developers if d)[:120] or None,
        "year": year_of(product.get("globalReleaseDate") or product.get("gogReleaseDate")),
    }
    return details, pictures


# ------------------------------------------------------------------ Epic
EPIC_KINDS = (
    ("cover", ("DieselGameBoxTall", "OfferImageTall", "Thumbnail")),
    ("hero", ("DieselGameBox", "OfferImageWide", "DieselStoreFrontWide")),
    ("logo", ("DieselGameBoxLogo",)),
)


def epic_images(key_images: Any) -> dict[str, str]:
    """Picture addresses from an Epic catalog item's or offer's ``keyImages``."""
    by_type: dict[str, str] = {}
    for img in key_images or []:
        if isinstance(img, dict) and isinstance(img.get("url"), str) and img.get("type"):
            by_type.setdefault(str(img["type"]), img["url"])
    out: dict[str, str] = {}
    for kind, types in EPIC_KINDS:
        url = next((by_type[t] for t in types if t in by_type), None)
        if url:
            out[kind] = url
    return out


# -------------------------------------------------------------- Nintendo
# The search behind Nintendo's European website. No key; unofficial.
NINTENDO_SEARCH = "https://searching.nintendo-europe.com/en/select"
NINTENDO_FILTER = "type:GAME AND system_type:nintendoswitch*"


def nintendo_params(title: str) -> dict[str, str]:
    return {"q": title, "fq": NINTENDO_FILTER, "rows": "8", "wt": "json"}


def nintendo_docs(body: Any) -> list[dict]:
    docs = ((body or {}).get("response") or {}).get("docs") if isinstance(body, dict) else None
    return [d for d in docs or [] if isinstance(d, dict) and isinstance(d.get("title"), str)]


def _https(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    return url if url.startswith("https://") else None


def nintendo_details(doc: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """(details, pictures) from one Nintendo search result. Nintendo gives a box
    (packshot) and a wide banner; the banner is small, so it is used as the
    header behind a list row rather than as the game page's big banner."""
    if not isinstance(doc, dict):
        return {}, {}
    pictures: dict[str, str] = {}
    cover = _https(doc.get("image_url"))
    if cover:
        pictures["cover"] = cover
    wide = _https(doc.get("image_url_h2x1_s")) or _https(doc.get("image_url_h16x9_s"))
    if wide:
        pictures["header"] = wide
    genres = [g for g in doc.get("pretty_game_categories_txt") or [] if isinstance(g, str)]
    released = doc.get("dates_released_dts") or [doc.get("pretty_date_s")]
    details = {
        "description": plain(doc.get("product_catalog_description_s") or doc.get("excerpt")),
        "genre": ", ".join(genres[:3]) or None,
        "developer": None,  # Nintendo lists the publisher, not the developer
        "year": year_of(released[0] if isinstance(released, list) and released else None),
    }
    return details, pictures


# ---------------------------------------------------------- RetroManager
# RetroManager's pictures are kept on the home network, so they are marked
# "rm:<media path>" and fetched from the RetroManager address in Settings,
# signed in as its profile (see art/retro.py), never through the internet guard.
RETRO_PREFIX = "rm:"
# Each kind takes the first of RetroManager's fields that the game has. The
# fields are RetroManager's media folders (box2d, mix...), found by ROM name
# even when gamelist.xml doesn't link them, plus gamelist's own "image" link.
RETRO_KINDS = (
    # The box, as RetroManager's shelves and Fill the gaps show it; failing
    # that, the picture RetroManager's game panel shows (usually the Mix).
    ("cover", ("box2d", "box3d", "posters", "image", "mix", "images")),
    # RetroManager's game panel shows the screenshot behind the details; fan
    # art is used first when there is some, as a wide banner is what this is.
    ("hero", ("fanart", "screenshot", "screenshottitle")),
    ("logo", ("wheel", "marquee")),
    # The landscape picture: RetroManager's own default picture, the Mix.
    ("header", ("mix", "images")),
    ("screenshot_1", ("screenshot",)),
    ("screenshot_2", ("screenshottitle",)),
)


def retro_images(game: Any) -> dict[str, str]:
    """Picture paths from one RetroManager game (``/api/systems/<s>/games``)."""
    if not isinstance(game, dict):
        return {}
    out: dict[str, str] = {}
    for kind, fields in RETRO_KINDS:
        path = next((game[f] for f in fields if isinstance(game.get(f), str) and game[f].strip()), None)
        if path and safe_media_path(path):
            out[kind] = RETRO_PREFIX + safe_media_path(path)
    return out


def safe_media_path(path: str) -> str | None:
    """A RetroManager media path (``<system>/<folder>/<file>``) or None if it
    could reach outside RetroManager's media folder."""
    clean = path.strip().removeprefix("./").replace("\\", "/")
    parts = clean.split("/")
    if not clean or clean.startswith("/") or "://" in clean or any(p in ("", ".", "..") for p in parts):
        return None
    if len(parts) < 3 or any(ord(ch) < 32 for ch in clean):
        return None
    return clean
