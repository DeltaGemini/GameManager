"""SteamGridDB: community-made covers, banners and logos, as a last resort.

Optional and off until a free API key is entered in Settings › Art
(STEAMGRIDDB_API_KEY, kept in the data volume like the other keys). Asked only
for games that still lack a cover, banner or logo after the stores, RetroManager
and IGDB. A game on Steam is looked up by its Steam app id; any other by title,
with the same strict matching as IGDB (numbers in titles must agree).
https://www.steamgriddb.com/api/v2
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from ..config import Config
from ..importers.base import Credential
from ..matching import best_title_match

API = "https://www.steamgriddb.com/api/v2"
KEY_NAME = "STEAMGRIDDB_API_KEY"
CREDENTIALS = (
    Credential(
        "SteamGridDB API key",
        KEY_NAME,
        hint="Free from steamgriddb.com: sign in, then Preferences › API.",
    ),
)
STATIC = {"types": "static", "nsfw": "false", "humor": "false"}
COVER_SIZES = "600x900,342x482,660x930"


class SteamGridDBError(Exception):
    """A request failed. The message is safe to show; it never holds the key."""

    def __init__(self, message: str, *, auth: bool = False, limited: bool = False):
        super().__init__(message)
        self.auth = auth
        self.limited = limited


class SteamGridDB:
    def __init__(self, config: Config, client: httpx.Client):
        self.config = config
        self.client = client

    @property
    def configured(self) -> bool:
        return self.config.has(KEY_NAME)

    def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            resp = self.client.get(
                f"{API}/{path}",
                params=params,
                headers={"Authorization": f"Bearer {self.config.secret(KEY_NAME)}"},
            )
        except httpx.HTTPError as exc:
            raise SteamGridDBError(f"Could not reach SteamGridDB ({type(exc).__name__}).") from None
        if resp.status_code in (401, 403):
            raise SteamGridDBError("SteamGridDB rejected the API key.", auth=True)
        if resp.status_code == 404:
            return []
        if resp.status_code == 429:
            raise SteamGridDBError("SteamGridDB is limiting requests.", limited=True)
        if resp.status_code != 200:
            raise SteamGridDBError(f"SteamGridDB answered HTTP {resp.status_code}.")
        try:
            body = resp.json()
        except ValueError:
            raise SteamGridDBError("SteamGridDB sent an answer that isn't JSON.") from None
        if not isinstance(body, dict) or not body.get("success"):
            return []
        return body.get("data") or []

    def test(self) -> str:
        self._get("search/autocomplete/" + quote("portal", safe=""))
        return "Connection works."

    def search(self, title: str) -> list[dict]:
        """Games whose names match ``title``: [{id, name, year}]."""
        found = self._get("search/autocomplete/" + quote(title.strip()[:100] or "?", safe=""))
        out = []
        for g in found if isinstance(found, list) else []:
            if isinstance(g, dict) and str(g.get("id", "")).isdigit() and isinstance(g.get("name"), str):
                year = None
                if isinstance(g.get("release_date"), int | float) and g["release_date"] > 0:
                    year = datetime.fromtimestamp(g["release_date"], tz=UTC).year
                out.append({"id": int(g["id"]), "name": g["name"], "year": year})
        return out

    def _first(self, path: str, params: dict) -> str | None:
        items = self._get(path, params)
        for item in items if isinstance(items, list) else []:
            url = item.get("url") if isinstance(item, dict) else None
            if isinstance(url, str) and url.startswith("https://"):
                return url
        return None

    def images(self, game_id: int) -> dict[str, str]:
        """The best-voted cover, banner and logo of one SteamGridDB game."""
        out: dict[str, str] = {}
        for kind, path, params in (
            ("cover", f"grids/game/{int(game_id)}", {**STATIC, "dimensions": COVER_SIZES}),
            ("hero", f"heroes/game/{int(game_id)}", STATIC),
            ("logo", f"logos/game/{int(game_id)}", STATIC),
        ):
            url = self._first(path, params)
            if url:
                out[kind] = url
        return out

    def lookup(self, title: str, steam_appid: str | None = None) -> tuple[int | None, dict[str, str]]:
        """(SteamGridDB game id, pictures) for a game, or (None, {}) if not found."""
        if steam_appid and steam_appid.isdigit():
            game = self._get(f"games/steam/{steam_appid}")
            if isinstance(game, dict) and str(game.get("id", "")).isdigit():
                return int(game["id"]), self.images(int(game["id"]))
        match = best_title_match(title, self.search(title))
        if match is None:
            return None, {}
        return match["id"], self.images(match["id"])
