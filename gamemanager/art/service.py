"""The background job that fills in pictures and details after a sync.

Two passes, so that the stores always come before IGDB:

1. ``collect``: for games not looked at yet, ask the stores for details and
   extra pictures (Steam's store page for screenshots and a description, GOG's
   public catalogue for its box art). Details only fill fields that are empty.
2. (IGDB runs here, in ``SyncService.fetch_metadata``, filling what is left.)
3. ``download``: for each kind of picture a game lacks, try each source in
   ``ART_ORDER`` until one downloads, and keep it in the data volume.

Like RetroManager, a source that starts limiting requests is left alone for
the rest of the run rather than asked for every game.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from ..db import Database
from ..settings_store import Settings
from . import sources
from .fetch import FetchError, Resolver, download, system_resolver
from .store import MAX_SCREENSHOTS, ArtError, ArtStore

log = logging.getLogger("gamemanager.art")

# Where pictures are taken from, best first. IGDB is the fallback for everything.
# PlayStation's own picture is a square icon, so IGDB's box art is tried first.
ART_ORDER = ["steam", "gog", "epic", "xbox", "switch", "ubi", "ea", "retro", "igdb", "psn"]
SOURCE_LABELS = {
    "steam": "Steam",
    "gog": "GOG",
    "epic": "Epic",
    "igdb": "IGDB",
    "psn": "PlayStation",
    "xbox": "Xbox",
}
SINGLE_KINDS = ("cover", "hero", "logo", "header")
BATCH = 300  # games per run; the rest wait for the next run
STEAM_PAUSE = 1.6  # Steam's store allows about 200 requests in 5 minutes
GOG_PAUSE = 0.4


def candidates(entries: list[dict], igdb_images: dict[str, str]) -> list[tuple[str, dict[str, str]]]:
    """[(source, {kind: url})] in ART_ORDER, from a game's entries and IGDB."""
    found: list[tuple[str, dict[str, str]]] = []
    for e in entries:
        images = load_images(e.get("images"))
        if images:
            found.append((e["source"], images))
    if igdb_images:
        found.append(("igdb", igdb_images))
    found.sort(key=lambda c: ART_ORDER.index(c[0]) if c[0] in ART_ORDER else ART_ORDER.index("igdb"))
    return found


def load_images(raw: Any) -> dict[str, str]:
    if not raw:
        return {}
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    if not isinstance(value, dict):
        return {}
    return {str(k): v for k, v in value.items() if isinstance(v, str) and v.startswith(("https://", "//"))}


class ArtService:
    def __init__(
        self,
        db: Database,
        store: ArtStore,
        settings: Settings,
        client_factory: Callable[[], httpx.Client],
        *,
        resolver: Resolver = system_resolver,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.db = db
        self.store = store
        self.settings = settings
        self._client_factory = client_factory
        self.resolver = resolver
        self.sleep = sleep

    @property
    def enabled(self) -> bool:
        return self.store.available and bool(self.settings.get("art_enabled"))

    # ------------------------------------------------------------ collect
    def collect(self, limit: int = BATCH) -> int:
        """Store details and extra pictures for games not looked at yet. Returns games done."""
        if not self.enabled:
            return 0
        rows = self.db.query(
            "SELECT id FROM games WHERE store_checked_at IS NULL ORDER BY kind = 'dlc', id LIMIT ?", (limit,)
        )
        steam_ok, gog_ok, done = True, True, 0
        with self._client_factory() as client:
            for row in rows:
                entries = [
                    dict(e)
                    for e in self.db.query(
                        "SELECT id, source, external_id, images FROM entries WHERE game_id = ?", (row["id"],)
                    )
                ]
                steam = next(
                    (e for e in entries if e["source"] == "steam" and e["external_id"].isdigit()), None
                )
                gog = next((e for e in entries if e["source"] == "gog" and e["external_id"].isdigit()), None)
                if steam and steam_ok:
                    steam_ok = self._steam(client, row["id"], steam)
                    self.sleep(STEAM_PAUSE)
                    if not steam_ok:
                        continue  # Steam is limiting: look at this game again next run
                if gog and gog_ok:
                    gog_ok = self._gog(client, row["id"], gog)
                    self.sleep(GOG_PAUSE)
                    if not gog_ok:
                        continue
                self.db.execute(
                    "UPDATE games SET store_checked_at = datetime('now') WHERE id = ?", (row["id"],)
                )
                done += 1
        return done

    def _get_json(self, client: httpx.Client, url: str, params: dict | None = None) -> tuple[int, Any]:
        try:
            resp = client.get(url, params=params, headers={"User-Agent": "GameManager"})
        except httpx.HTTPError:
            return 0, None
        if resp.status_code != 200:
            return resp.status_code, None
        try:
            return 200, resp.json()
        except ValueError:
            return 200, None

    def _steam(self, client: httpx.Client, game_id: int, entry: dict) -> bool:
        """Steam store page: description, genres, year, developer, screenshots. False if limited."""
        appid = entry["external_id"]
        status, body = self._get_json(client, sources.STEAM_APPDETAILS, {"appids": appid, "l": "english"})
        if status in (429, 403):
            log.info("Steam store is limiting requests; stopping for this run")
            return False
        data = ((body or {}).get(appid) or {}) if isinstance(body, dict) else {}
        if data.get("success") and isinstance(data.get("data"), dict):
            details, pictures = sources.steam_details(data["data"])
            self._fill(game_id, details)
            self._add_images(entry, pictures, replace=False)
        return True

    def _gog(self, client: httpx.Client, game_id: int, entry: dict) -> bool:
        status, body = self._get_json(
            client, sources.GOG_GAME.format(id=entry["external_id"]), {"locale": "en-US"}
        )
        if status == 429:
            return False
        if isinstance(body, dict):
            details, pictures = sources.gog_details(body)
            self._fill(game_id, details)
            self._add_images(entry, pictures, replace=True)
        return True

    def _fill(self, game_id: int, details: dict[str, Any]) -> None:
        """Fill only the fields that are still empty."""
        self.db.execute(
            "UPDATE games SET description = COALESCE(description, ?), genre = COALESCE(genre, ?), "
            "developer = COALESCE(developer, ?), year = COALESCE(year, ?) WHERE id = ?",
            (
                details.get("description"),
                details.get("genre"),
                details.get("developer"),
                details.get("year"),
                game_id,
            ),
        )

    def _add_images(self, entry: dict, pictures: dict[str, str], *, replace: bool) -> None:
        if not pictures:
            return
        current = load_images(entry.get("images"))
        merged = {**current, **pictures} if replace else {**pictures, **current}
        entry["images"] = json.dumps(merged, sort_keys=True)
        self.db.execute("UPDATE entries SET images = ? WHERE id = ?", (entry["images"], entry["id"]))

    # ----------------------------------------------------------- download
    def download(self, limit: int = BATCH) -> int:
        """Download missing pictures for games not finished yet. Returns pictures saved."""
        if not self.enabled:
            return 0
        want_shots = bool(self.settings.get("art_screenshots"))
        rows = self.db.query(
            "SELECT id, igdb_images FROM games WHERE art_checked_at IS NULL ORDER BY kind = 'dlc', id LIMIT ?",
            (limit,),
        )
        limited: set[str] = set()
        saved = 0
        with self._client_factory() as client:
            for row in rows:
                entries = [
                    dict(e)
                    for e in self.db.query(
                        "SELECT source, images FROM entries WHERE game_id = ?", (row["id"],)
                    )
                ]
                offers = candidates(entries, load_images(row["igdb_images"]))
                have = self.store.pictures(row["id"])
                for kind in SINGLE_KINDS:
                    if (kind, 0) in have:
                        continue
                    for source, images in offers:
                        if source in limited or kind not in images:
                            continue
                        result = self._fetch(client, row["id"], kind, 0, source, images[kind])
                        if result == "limited":
                            limited.add(source)
                        if result == "ok":
                            saved += 1
                            break
                if want_shots and not any(k == "screenshot" for k, _ in have):
                    saved += self._screenshots(client, row["id"], offers, limited)
                self.db.execute(
                    "UPDATE games SET art_checked_at = datetime('now') WHERE id = ?", (row["id"],)
                )
        self.store.prune()
        return saved

    def _screenshots(self, client: httpx.Client, game_id: int, offers: list, limited: set[str]) -> int:
        for source, images in offers:
            shots = sorted(
                (sources.split_kind(k)[1], url) for k, url in images.items() if k.startswith("screenshot_")
            )
            if not shots or source in limited:
                continue
            saved = 0
            for _n, url in shots[:MAX_SCREENSHOTS]:
                result = self._fetch(client, game_id, "screenshot", saved + 1, source, url)
                if result == "limited":
                    limited.add(source)
                    break
                if result == "ok":
                    saved += 1
            if saved:
                return saved
        return 0

    def _fetch(self, client: httpx.Client, game_id: int, kind: str, n: int, source: str, url: str) -> str:
        try:
            data = download(client, url, resolver=self.resolver)
            self.store.save(game_id, kind, n, source, url, data)
            return "ok"
        except FetchError as exc:
            if exc.limited:
                return "limited"
            if not exc.missing:
                log.info("Picture for game %s (%s from %s) skipped: %s", game_id, kind, source, exc)
            return "missing"
        except ArtError as exc:
            log.info("Picture for game %s (%s from %s) unusable: %s", game_id, kind, source, exc)
            return "missing"

    # -------------------------------------------------------------- admin
    def refresh(self) -> None:
        """Look again at every game: details from the stores and any missing pictures."""
        self.db.execute("UPDATE games SET store_checked_at = NULL, art_checked_at = NULL")

    def pending(self) -> int:
        row = self.db.one(
            "SELECT COUNT(*) AS n FROM games WHERE art_checked_at IS NULL OR store_checked_at IS NULL"
        )
        return row["n"] if row else 0
