"""RetroManager importer (read only).

RetroManager (DeltaGemini/RetroManager) keeps an EmulationStation-style library
and serves it over a JSON HTTP API on the home network. It has no export file
and no API tokens. This importer reads one route:

    GET {RETROMANAGER_URL}/api/shelf

which returns every system with its games in one cached response::

    {"success": true,
     "shelves": [{"system": "snes", "full_name": "Super Nintendo",
                  "games": [{"path": "./Game.sfc", "name": "Game",
                             "year": "1994", "rom_exists": true, ...}]}]}

A game is identified by its system folder plus its ROM path (``./`` removed),
which is also how RetroManager itself names games. Entries whose ROM file is
missing (``rom_exists: false``) are not owned games and are skipped.

Login: RetroManager's profiles are off by default, and then every read is
open. If login is switched on, set RETROMANAGER_PROFILE to a profile name
(a "player" profile is enough and needs no PIN; an admin also needs
RETROMANAGER_PIN). The importer signs in with POST /api/accounts/login and
sends the ``rm_profile`` cookie it gets back.

Links open the game in RetroManager's Library page, the same way RetroManager's
own pages link to a game: ``{base}/?system=<system>&game=./<rom path>``.

Instead of the address, RETROMANAGER_EXPORT_FILE can point at a saved copy of
the /api/shelf response (for example ``curl <address>/api/shelf > shelf.json``)
mounted into the container. Links then need RETROMANAGER_URL set as well.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode

import httpx

from .base import Credential, ImportedItem, Importer, ImporterError, ImportOptions

SHELF_PATH = "/api/shelf"
LOGIN_PATH = "/api/accounts/login"
COOKIE = "rm_profile"


def _rom(path: str) -> str:
    """RetroManager's ROM paths start with './' in gamelists; ids and links drop it."""
    while path.startswith("./"):
        path = path[2:]
    return path


def game_link(base: str, system: str, rom: str) -> str:
    """The RetroManager Library page with this game open."""
    return f"{base.rstrip('/')}/?{urlencode({'system': system, 'game': f'./{rom}'})}"


def _year(value: Any) -> int | None:
    text = str(value or "")[:4]
    return int(text) if text.isdigit() and 1950 <= int(text) <= 2100 else None


def parse_shelf(data: Any, base_url: str = "") -> list[ImportedItem]:
    """Turn RetroManager's /api/shelf response into ImportedItems."""
    if not isinstance(data, dict) or not isinstance(data.get("shelves"), list):
        if isinstance(data, dict) and data.get("success") is False:
            raise ImporterError("RetroManager could not list its games.")
        raise ImporterError("RetroManager's answer is not its /api/shelf game list.")
    items: list[ImportedItem] = []
    for shelf in data["shelves"]:
        if not isinstance(shelf, dict):
            continue
        system = str(shelf.get("system") or "").strip()
        if not system:
            continue
        platform = str(shelf.get("full_name") or system)
        for game in shelf.get("games") or []:
            if not isinstance(game, dict) or game.get("rom_exists") is False:
                continue
            rom = _rom(str(game.get("path") or "").strip())
            title = str(game.get("name") or "").strip()
            if not rom or not title:
                continue
            items.append(
                ImportedItem(
                    external_id=f"{system}/{rom}",
                    title=title,
                    platform=platform,
                    year=_year(game.get("year") or game.get("releasedate")),
                    store_url=game_link(base_url, system, rom) if base_url else None,
                )
            )
    return items


class RetroManagerImporter(Importer):
    key = "retro"
    label = "RetroManager"
    group = "retro"
    short = "RETRO"
    color = "#F5B544"
    method = "Reads RetroManager's game list (its /api/shelf route) on the home network. Read only."
    credentials = (
        Credential("RetroManager address", "RETROMANAGER_URL", optional=True),
        Credential("Profile to sign in as (only if login is on)", "RETROMANAGER_PROFILE", optional=True),
        Credential("PIN (only for an admin profile)", "RETROMANAGER_PIN", optional=True),
        Credential(
            "Saved /api/shelf file (instead of the address)", "RETROMANAGER_EXPORT_FILE", optional=True
        ),
    )

    def is_configured(self) -> bool:
        return self.config.has("RETROMANAGER_URL") or self.config.has("RETROMANAGER_EXPORT_FILE")

    def missing(self) -> list[str]:
        return [] if self.is_configured() else ["RETROMANAGER_URL or RETROMANAGER_EXPORT_FILE"]

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        base = self.config.secret("RETROMANAGER_URL").rstrip("/")
        if self.config.has("RETROMANAGER_EXPORT_FILE"):
            data = self._read_file(self.config.secret("RETROMANAGER_EXPORT_FILE"))
        elif base:
            data = self._fetch_http(base)
        else:
            raise ImporterError("Set RETROMANAGER_URL or RETROMANAGER_EXPORT_FILE.", auth=True)
        return parse_shelf(data, base)

    def _get(self, url: str, cookie: str = "") -> httpx.Response:
        headers = {"Accept": "application/json"}
        if cookie:
            headers["Cookie"] = f"{COOKIE}={cookie}"
        try:
            return self.client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach RetroManager: {type(exc).__name__}") from None

    def _sign_in(self, base: str) -> str:
        profile = self.config.secret("RETROMANAGER_PROFILE")
        if not profile:
            raise ImporterError(
                "RetroManager has login switched on. Set RETROMANAGER_PROFILE to a profile to read as.",
                auth=True,
            )
        body = {"profile": profile, "pin": self.config.secret("RETROMANAGER_PIN")}
        try:
            resp = self.client.post(base + LOGIN_PATH, json=body, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach RetroManager: {type(exc).__name__}") from None
        if resp.status_code == 404:
            raise ImporterError("RetroManager does not know the profile in RETROMANAGER_PROFILE.", auth=True)
        if resp.status_code == 403:
            raise ImporterError(
                "RetroManager wants the right PIN in RETROMANAGER_PIN for that profile.", auth=True
            )
        token = resp.cookies.get(COOKIE)
        if resp.status_code >= 400 or not token:
            raise ImporterError(f"RetroManager sign-in failed (HTTP {resp.status_code}).", auth=True)
        return token

    def _fetch_http(self, base: str) -> Any:
        url = base + SHELF_PATH
        resp = self._get(url)
        if resp.status_code == 401:
            resp = self._get(url, cookie=self._sign_in(base))
        if resp.status_code in (401, 403):
            raise ImporterError("RetroManager refused to list its games for that profile.", auth=True)
        if resp.status_code >= 400:
            raise ImporterError(f"RetroManager answered HTTP {resp.status_code}.")
        try:
            return resp.json()
        except ValueError:
            raise ImporterError("RetroManager sent a response that is not JSON.") from None

    @staticmethod
    def _read_file(path: str) -> Any:
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            raise ImporterError("The saved RetroManager game list was not found.") from None
        except (OSError, ValueError):
            raise ImporterError("The saved RetroManager game list could not be read as JSON.") from None
