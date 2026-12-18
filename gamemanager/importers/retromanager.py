"""RetroManager importer (read only).

RetroManager's exact data format is not wired in yet, so this importer is a
small adapter that accepts a JSON game list from either:

* an HTTP endpoint: RETROMANAGER_URL + RETROMANAGER_GAMES_PATH, with an
  optional bearer token in RETROMANAGER_TOKEN, or
* a JSON file exported by RetroManager and mounted into the container:
  RETROMANAGER_EXPORT_FILE.

The JSON can be a list of games, or an object holding the list under one of
``games``, ``items``, ``roms``, ``data`` or ``results``. Each game needs an id
and a title; common alternative field names are accepted (see FIELD_ALIASES).
Swap ``parse_games`` when RetroManager's real format is known.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from .base import Credential, ImportedItem, Importer, ImporterError, ImportOptions

LIST_KEYS = ("games", "items", "roms", "data", "results")
FIELD_ALIASES = {
    "id": ("id", "game_id", "rom_id", "slug", "path", "file"),
    "title": ("title", "name", "game", "display_name"),
    "system": ("system", "platform", "console", "system_name"),
    "year": ("year", "release_year", "released", "releasedate", "release_date"),
    "url": ("url", "link", "href"),
}


def _pick(game: dict[str, Any], field: str) -> Any:
    for name in FIELD_ALIASES[field]:
        value = game.get(name)
        if value not in (None, ""):
            return value
    return None


def _year(value: Any) -> int | None:
    if value is None:
        return None
    m = re.search(r"(19|20)\d{2}", str(value))
    return int(m.group(0)) if m else None


def parse_games(data: Any, link_template: str, base_url: str) -> list[ImportedItem]:
    if isinstance(data, dict):
        for key in LIST_KEYS:
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        raise ImporterError("RetroManager data is not a list of games.")
    items: list[ImportedItem] = []
    for game in data:
        if not isinstance(game, dict):
            continue
        title = _pick(game, "title")
        ident = _pick(game, "id") or title
        if not title or not ident:
            continue
        system = _pick(game, "system")
        system_text = str(system) if system else ""
        url = _pick(game, "url")
        if url and base_url and str(url).startswith("/"):
            url = base_url.rstrip("/") + str(url)
        if not url and link_template and base_url:
            url = link_template.format(base=base_url.rstrip("/"), id=ident, system=system_text)
        items.append(
            ImportedItem(
                external_id=f"{system_text}:{ident}" if system_text else str(ident),
                title=str(title),
                platform=system_text or None,
                year=_year(_pick(game, "year")),
                store_url=str(url) if url else None,
            )
        )
    return items


class RetroManagerImporter(Importer):
    key = "retro"
    label = "RetroManager"
    group = "retro"
    short = "RETRO"
    color = "#F5B544"
    method = "Reads RetroManager's game list on the home network, or a JSON export of it. Read only."
    credentials = (
        Credential("RetroManager address", "RETROMANAGER_URL", optional=True),
        Credential("Read-only token", "RETROMANAGER_TOKEN", optional=True),
        Credential("Export file path (instead of the address)", "RETROMANAGER_EXPORT_FILE", optional=True),
    )

    def is_configured(self) -> bool:
        return self.config.has("RETROMANAGER_URL") or self.config.has("RETROMANAGER_EXPORT_FILE")

    def missing(self) -> list[str]:
        return [] if self.is_configured() else ["RETROMANAGER_URL or RETROMANAGER_EXPORT_FILE"]

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        base = self.config.secret("RETROMANAGER_URL")
        template = self.config.env.get("RETROMANAGER_LINK_TEMPLATE", "{base}/games/{id}")
        if base:
            data = self._fetch_http(base)
        elif self.config.has("RETROMANAGER_EXPORT_FILE"):
            data = self._read_file(self.config.secret("RETROMANAGER_EXPORT_FILE"))
        else:
            raise ImporterError("Set RETROMANAGER_URL or RETROMANAGER_EXPORT_FILE.", auth=True)
        return parse_games(data, template, base)

    def _fetch_http(self, base: str) -> Any:
        path = self.config.env.get("RETROMANAGER_GAMES_PATH", "/api/games")
        headers = {"Accept": "application/json"}
        token = self.config.secret("RETROMANAGER_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            resp = self.client.get(base.rstrip("/") + path, headers=headers)
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach RetroManager: {type(exc).__name__}") from None
        if resp.status_code in (401, 403):
            raise ImporterError("RetroManager rejected the token.", auth=True)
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
            raise ImporterError("The RetroManager export file was not found.") from None
        except (OSError, ValueError):
            raise ImporterError("The RetroManager export file could not be read as JSON.") from None
