"""The background job that fills in pictures and details after a sync.

Two passes, so that the stores always come before IGDB:

1. ``collect``: for games not looked at yet, ask the stores for details and
   extra pictures (Steam's store page for screenshots and a description, GOG's
   public catalogue for its box art, Nintendo's European store for Switch
   games). Details only fill fields that are empty.
2. (IGDB runs here, in ``SyncService.fetch_metadata``, filling what is left.)
3. ``download``: for each kind of picture a game lacks, try each source in
   ``ART_ORDER`` until one downloads, and keep it in the data volume. A source
   picked by hand on the game's "Change pictures" page always comes first.
   SteamGridDB, when its key is entered, is asked last, only for games still
   missing a cover, banner or logo.

RetroManager's pictures (``rm:`` paths) are fetched from the RetroManager
address in Settings by ``retro.RetroMedia``; everything else only from the
internet (``fetch.download``).

Like RetroManager, a source that starts limiting requests is left alone for
the rest of the run rather than asked for every game.

Progress lives in the database, game by game (``store_checked_at`` and
``art_checked_at``), and each picture is written whole before it replaces the
old one, so a run cut short by a container restart loses nothing: the next run
starts with the games that are still waiting and keeps every picture saved.
``should_stop`` lets a run end cleanly between games when GameManager shuts down.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from ..config import Config
from ..db import Database
from ..matching import best_title_match
from ..settings_store import Settings
from . import sources
from .fetch import FetchError, Resolver, download, system_resolver
from .retro import RetroMedia
from .steamgriddb import SteamGridDB, SteamGridDBError
from .store import MAX_SCREENSHOTS, ArtError, ArtStore, Picture

log = logging.getLogger("gamemanager.art")

# Where pictures are taken from, best first. IGDB is the fallback for everything.
# PlayStation's own picture is a square icon, so IGDB's box art is tried first.
# SteamGridDB (community art, needs a key) is the last resort.
ART_ORDER = [
    "steam",
    "gog",
    "epic",
    "xbox",
    "switch",
    "nintendo",
    "ubi",
    "ea",
    "retro",
    "igdb",
    "psn",
    "steamgriddb",
]
SOURCE_LABELS = {
    "steam": "Steam",
    "gog": "GOG",
    "epic": "Epic",
    "igdb": "IGDB",
    "psn": "PlayStation",
    "xbox": "Xbox",
    "switch": "Nintendo",
    "nintendo": "Nintendo",
    "retro": "RetroManager",
    "steamgriddb": "SteamGridDB",
}
SINGLE_KINDS = ("cover", "hero", "logo", "header")
PICK_KINDS = (*SINGLE_KINDS, "screenshot")
SGDB_KINDS = ("cover", "hero", "logo")  # what SteamGridDB offers
NO_PICTURE = "none"  # a choice of "no picture of this kind"
RETRO_GONE = "gone"  # RetroManager no longer has a picture of that kind
SGDB_KEY = "sgdb"  # its row in integration_state (set, rejected...)
BATCH = 300  # games per run; the rest wait for the next run
STEAM_PAUSE = 1.6  # Steam's store allows about 200 requests in 5 minutes
GOG_PAUSE = 0.4
NINTENDO_PAUSE = 0.5
SGDB_PAUSE = 0.3


def candidates(
    entries: list[dict], igdb_images: dict[str, str], sgdb_images: dict[str, str] | None = None
) -> list[tuple[str, dict[str, str]]]:
    """[(source, {kind: url})] in ART_ORDER, from a game's entries, IGDB and SteamGridDB."""
    found: list[tuple[str, dict[str, str]]] = []
    for e in entries:
        images = load_images(e.get("images"), retro=e["source"] == "retro")
        if images and all(e["source"] != s for s, _ in found):
            found.append((e["source"], images))
    if igdb_images:
        found.append(("igdb", igdb_images))
    if sgdb_images:
        found.append(("steamgriddb", sgdb_images))
    found.sort(key=lambda c: ART_ORDER.index(c[0]) if c[0] in ART_ORDER else ART_ORDER.index("igdb"))
    return found


def load_images(raw: Any, *, retro: bool = False) -> dict[str, str]:
    """{kind: url} from a stored JSON column. Only RetroManager's own entries may
    carry ``rm:`` paths (pictures on the home network)."""
    if not raw:
        return {}
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    if not isinstance(value, dict):
        return {}
    allowed = ("https://", "//", sources.RETRO_PREFIX) if retro else ("https://", "//")
    return {str(k): v for k, v in value.items() if isinstance(v, str) and v.startswith(allowed)}


def screenshot_urls(images: dict[str, str]) -> list[str]:
    shots = sorted(
        (sources.split_kind(k)[1], url) for k, url in images.items() if k.startswith("screenshot_")
    )
    return [url for _n, url in shots[:MAX_SCREENSHOTS]]


def offer_for(images: dict[str, str], kind: str) -> str | None:
    """The address a source offers for one kind (a screenshot: its first one)."""
    if kind == "screenshot":
        shots = screenshot_urls(images)
        return shots[0] if shots else None
    return images.get(kind)


class ArtService:
    def __init__(
        self,
        db: Database,
        store: ArtStore,
        settings: Settings,
        client_factory: Callable[[], httpx.Client],
        *,
        config: Config | None = None,
        resolver: Resolver = system_resolver,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.db = db
        self.store = store
        self.settings = settings
        self.config = config or Config()
        self._client_factory = client_factory
        self.resolver = resolver
        self.sleep = sleep
        self.should_stop: Callable[[], bool] = lambda: False
        self._retro: RetroMedia | None = None

    @property
    def enabled(self) -> bool:
        return self.store.available and bool(self.settings.get("art_enabled"))

    @property
    def sgdb_usable(self) -> bool:
        return bool(self.settings.get("art_sgdb")) and self.config.has("STEAMGRIDDB_API_KEY")

    # ------------------------------------------------------------ collect
    def collect(self, limit: int = BATCH) -> int:
        """Store details and extra pictures for games not looked at yet. Returns games done."""
        if not self.enabled:
            return 0
        rows = self.db.query(
            "SELECT id, title FROM games WHERE store_checked_at IS NULL ORDER BY kind = 'dlc', id LIMIT ?",
            (limit,),
        )
        steam_ok, gog_ok, done = True, True, 0
        nintendo_ok = bool(self.settings.get("art_nintendo"))
        with self._client_factory() as client:
            for row in rows:
                if self.should_stop():
                    break
                entries = [
                    dict(e)
                    for e in self.db.query(
                        "SELECT id, source, external_id, title, images FROM entries WHERE game_id = ?",
                        (row["id"],),
                    )
                ]
                steam = next(
                    (e for e in entries if e["source"] == "steam" and e["external_id"].isdigit()), None
                )
                gog = next((e for e in entries if e["source"] == "gog" and e["external_id"].isdigit()), None)
                switch = next((e for e in entries if e["source"] in ("switch", "nintendo")), None)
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
                if switch and nintendo_ok:
                    nintendo_ok = self._nintendo(client, row["id"], switch)
                    self.sleep(NINTENDO_PAUSE)
                    if not nintendo_ok:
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

    def _nintendo(self, client: httpx.Client, game_id: int, entry: dict) -> bool:
        """Nintendo's European store, searched by title: box art, banner, details."""
        status, body = self._get_json(
            client, sources.NINTENDO_SEARCH, sources.nintendo_params(entry["title"])
        )
        if status == 429:
            return False
        doc = best_title_match(entry["title"], sources.nintendo_docs(body), name=lambda d: d["title"])
        if doc is not None:
            details, pictures = sources.nintendo_details(doc)
            self._fill(game_id, details)
            self._add_images(entry, pictures, replace=False)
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
    def offers(self, game_id: int) -> list[tuple[str, dict[str, str]]]:
        """Every source's pictures for a game, best first."""
        row = self.db.one("SELECT igdb_images, sgdb_images FROM games WHERE id = ?", (game_id,))
        if row is None:
            return []
        entries = [
            dict(e) for e in self.db.query("SELECT source, images FROM entries WHERE game_id = ?", (game_id,))
        ]
        offers = candidates(entries, load_images(row["igdb_images"]), load_images(row["sgdb_images"]))
        if not self.settings.get("art_retro"):
            offers = [o for o in offers if o[0] != "retro"]
        return offers

    def choices(self, game_id: int) -> dict[str, str]:
        """{kind: source} picked by hand for a game."""
        return {
            r["kind"]: r["source"]
            for r in self.db.query("SELECT kind, source FROM art_choices WHERE game_id = ?", (game_id,))
        }

    @staticmethod
    def _chosen_first(offers: list, source: str | None) -> list:
        if not source:
            return offers
        return [o for o in offers if o[0] == source] + [o for o in offers if o[0] != source]

    def download(self, limit: int = BATCH) -> int:
        """Download missing pictures for games not finished yet. Returns pictures saved."""
        if not self.enabled:
            return 0
        want_shots = bool(self.settings.get("art_screenshots"))
        rows = self.db.query(
            "SELECT id, title, sgdb_checked_at FROM games WHERE art_checked_at IS NULL "
            "ORDER BY kind = 'dlc', id LIMIT ?",
            (limit,),
        )
        limited: set[str] = set()
        saved = 0
        with self._client_factory() as client:
            try:
                for row in rows:
                    if self.should_stop():
                        break
                    saved += self._download_game(client, row, want_shots, limited)
                    self.db.execute(
                        "UPDATE games SET art_checked_at = datetime('now') WHERE id = ?", (row["id"],)
                    )
            finally:
                self._close_retro()
        self.store.prune()
        return saved

    def _download_game(self, client: httpx.Client, row, want_shots: bool, limited: set[str]) -> int:
        game_id = row["id"]
        offers = self.offers(game_id)
        chosen = self.choices(game_id)
        have = self.store.pictures(game_id)
        saved = 0

        def fill(kinds, offers) -> None:
            nonlocal saved
            for kind in kinds:
                if chosen.get(kind) == NO_PICTURE:
                    continue
                if (kind, 0) in have:
                    moved = self._retro_moved(game_id, kind, have[(kind, 0)], offers, chosen)
                    if moved is None:
                        continue
                    if moved == RETRO_GONE:
                        # RetroManager no longer has it: let the next source fill it.
                        self.store.remove(game_id, kind)
                        del have[(kind, 0)]
                    else:
                        # RetroManager has another picture for it now (re-scraped,
                        # or a better folder): fetch that. Only from RetroManager,
                        # so the one kept stays if RetroManager can't be reached.
                        if "retro" not in limited:
                            result = self._fetch(client, game_id, kind, 0, "retro", moved)
                            if result == "limited":
                                limited.add("retro")
                            elif result == "ok":
                                saved += 1
                        continue
                for source, images in self._chosen_first(offers, chosen.get(kind)):
                    if source in limited or kind not in images:
                        continue
                    result = self._fetch(client, game_id, kind, 0, source, images[kind])
                    if result == "limited":
                        limited.add(source)
                    if result == "ok":
                        saved += 1
                        have[(kind, 0)] = True
                        break

        fill(SINGLE_KINDS, offers)
        # SteamGridDB, the last resort: only for a cover, banner or logo still missing.
        missing = [k for k in SGDB_KINDS if (k, 0) not in have and chosen.get(k) != NO_PICTURE]
        if (
            missing
            and row["sgdb_checked_at"] is None
            and self.sgdb_usable
            and SGDB_KEY not in limited
            and not any(s == "steamgriddb" for s, _ in offers)
        ):
            found = self._sgdb_lookup(client, game_id, row["title"], limited)
            if found:
                fill(missing, [("steamgriddb", found)])
        shots = {n: pic for (k, n), pic in have.items() if k == "screenshot"}
        if want_shots and chosen.get("screenshot") != NO_PICTURE:
            if not shots:
                saved += self._screenshots(
                    client, game_id, self._chosen_first(offers, chosen.get("screenshot")), limited
                )
            elif len(shots) < MAX_SCREENSHOTS:
                saved += self._more_screenshots(client, game_id, offers, shots, limited)
        return saved

    def _more_screenshots(
        self, client: httpx.Client, game_id: int, offers: list, shots: dict, limited: set[str]
    ) -> int:
        """Finish screenshots a run stopped part way through: the same source's
        remaining ones, after those already kept, which are never fetched again."""
        source = next(iter(shots.values())).source
        images = next((images for s, images in offers if s == source), None)
        if images is None or source in limited:
            return 0
        kept = {
            r["source_url"]
            for r in self.db.query(
                "SELECT source_url FROM art WHERE game_id = ? AND kind = 'screenshot'", (game_id,)
            )
        }
        n, saved = max(shots), 0
        for url in screenshot_urls(images):
            if n >= MAX_SCREENSHOTS:
                break
            if url in kept:
                continue
            result = self._fetch(client, game_id, "screenshot", n + 1, source, url)
            if result == "limited":
                limited.add(source)
                break
            if result == "ok":
                n += 1
                saved += 1
        return saved

    def _sgdb_lookup(
        self, client: httpx.Client, game_id: int, title: str, limited: set[str]
    ) -> dict[str, str]:
        steam = self.db.one(
            "SELECT external_id FROM entries WHERE game_id = ? AND source = 'steam' LIMIT 1", (game_id,)
        )
        try:
            sgdb_id, images = SteamGridDB(self.config, client).lookup(
                title, steam["external_id"] if steam else None
            )
        except SteamGridDBError as exc:
            limited.add(SGDB_KEY)
            if exc.auth:
                self._mark_sgdb("auth_error", str(exc))
            log.info("SteamGridDB skipped for this run: %s", exc)
            return {}
        self.sleep(SGDB_PAUSE)
        self.db.execute(
            "UPDATE games SET sgdb_id = ?, sgdb_images = ?, sgdb_checked_at = datetime('now') WHERE id = ?",
            (sgdb_id, json.dumps(images, sort_keys=True) if images else None, game_id),
        )
        return images

    def _mark_sgdb(self, status: str, message: str | None) -> None:
        self.db.execute(
            "INSERT INTO integration_state(source, status, message) VALUES (?, ?, ?) "
            "ON CONFLICT(source) DO UPDATE SET status = excluded.status, message = excluded.message",
            (SGDB_KEY, status, message),
        )

    def _screenshots(self, client: httpx.Client, game_id: int, offers: list, limited: set[str]) -> int:
        for source, images in offers:
            shots = screenshot_urls(images)
            if not shots or source in limited:
                continue
            saved = 0
            for url in shots:
                result = self._fetch(client, game_id, "screenshot", saved + 1, source, url)
                if result == "limited":
                    limited.add(source)
                    break
                if result == "ok":
                    saved += 1
            if saved:
                return saved
        return 0

    def _retro_media(self) -> RetroMedia:
        if self._retro is None:
            # Its own client: RetroManager's sign-in cookie never goes to another host.
            self._retro = RetroMedia(self.config, self._client_factory())
        return self._retro

    def _close_retro(self) -> None:
        if self._retro is not None:
            self._retro.client.close()
            self._retro = None

    def get_bytes(self, client: httpx.Client, source: str, url: str) -> bytes:
        """Download one offered picture. Raises FetchError."""
        if url.startswith(sources.RETRO_PREFIX):
            if source != "retro":
                raise FetchError("not a picture this source may offer", missing=True)
            return self._retro_media().get(url)
        return download(client, url, resolver=self.resolver)

    def _retro_moved(self, game_id: int, kind: str, pic: Any, offers, chosen: dict[str, str]) -> str | None:
        """For a kept picture that came from RetroManager: the ``rm:`` path to fetch
        instead when RetroManager now offers a different one, RETRO_GONE when it
        offers none of that kind any more, or None to keep it. Pictures picked by
        hand from another source, and RetroManager switched off, are left alone."""
        if not isinstance(pic, Picture) or pic.source != "retro" or chosen.get(kind) not in (None, "retro"):
            return None
        retro = next((images for source, images in offers if source == "retro"), None)
        if retro is None:
            return None
        offered = retro.get(kind)
        if not offered:
            return RETRO_GONE
        return offered if offered != self.store.source_url(game_id, kind) else None

    def _fetch(self, client: httpx.Client, game_id: int, kind: str, n: int, source: str, url: str) -> str:
        try:
            data = self.get_bytes(client, source, url)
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

    # ------------------------------------------------------ picked by hand
    def pick(self, game_id: int, kind: str, source: str) -> str:
        """Use one source's picture for a kind, now and after later runs. Returns a message."""
        if kind not in PICK_KINDS:
            raise ValueError("unknown kind")
        if source == NO_PICTURE:
            self.store.remove(game_id, kind)
            self._choose(game_id, kind, NO_PICTURE)
            return "No picture of that kind will be shown for this game."
        offer = next((images for s, images in self.offers(game_id) if s == source), None)
        url = offer_for(offer, kind) if offer else None
        if not url:
            return "That source has no such picture for this game any more."
        label = SOURCE_LABELS.get(source, source)
        with self._client_factory() as client:
            try:
                if kind == "screenshot":
                    shots = []
                    for u in screenshot_urls(offer):
                        try:
                            shots.append((u, self.get_bytes(client, source, u)))
                        except FetchError:
                            continue
                    if not shots:
                        return f"{label}'s screenshots could not be downloaded just now."
                    self.store.remove(game_id, "screenshot")
                    for n, (u, data) in enumerate(shots, start=1):
                        self.store.save(game_id, "screenshot", n, source, u, data)
                else:
                    self.store.save(game_id, kind, 0, source, url, self.get_bytes(client, source, url))
            except (FetchError, ArtError) as exc:
                return f"{label}'s picture could not be used: {exc}."
            finally:
                self._close_retro()
        self._choose(game_id, kind, source)
        return f"Now using {label}'s {'screenshots' if kind == 'screenshot' else kind}."

    def _choose(self, game_id: int, kind: str, source: str) -> None:
        self.db.execute(
            "INSERT INTO art_choices(game_id, kind, source) VALUES (?, ?, ?) "
            "ON CONFLICT(game_id, kind) DO UPDATE SET source = excluded.source",
            (game_id, kind, source),
        )

    def automatic(self, game_id: int, kind: str) -> None:
        """Forget a choice made by hand; the next run picks that kind again."""
        self.db.execute("DELETE FROM art_choices WHERE game_id = ? AND kind = ?", (game_id, kind))
        self.store.remove(game_id, kind)
        self.db.execute("UPDATE games SET art_checked_at = NULL WHERE id = ?", (game_id,))

    def preview(self, game_id: int, source: str, kind: str):
        """A small copy of one offered picture, for the "Change pictures" page.
        Only addresses the game's own sources offered are fetched, never one
        from the browser. Returns a path, or None."""
        offer = next((images for s, images in self.offers(game_id) if s == source), None)
        url = offer_for(offer, kind) if offer else None
        if not url:
            return None
        cached = self.store.preview_path(source + "|" + url)
        if cached is None or cached.is_file():
            return cached
        with self._client_factory() as client:
            try:
                self.store.save_preview(cached, self.get_bytes(client, source, url))
            except (FetchError, ArtError) as exc:
                log.info("Preview for game %s (%s from %s) skipped: %s", game_id, kind, source, exc)
                return None
            finally:
                self._close_retro()
        return cached

    def match_igdb(self, game_id: int, metadata) -> None:
        """Use another IGDB game's pictures (a match picked by hand)."""
        self.db.execute(
            "UPDATE games SET igdb_id = ?, igdb_images = ?, metadata_at = datetime('now'), "
            "meta_version = NULL, art_checked_at = NULL WHERE id = ?",
            (
                metadata.igdb_id,
                json.dumps(metadata.images, sort_keys=True) if metadata.images else None,
                game_id,
            ),
        )

    def match_sgdb(self, game_id: int, sgdb_id: int) -> int:
        """Use another SteamGridDB game's pictures. Returns how many it offers."""
        with self._client_factory() as client:
            images = SteamGridDB(self.config, client).images(sgdb_id)
        self.db.execute(
            "UPDATE games SET sgdb_id = ?, sgdb_images = ?, sgdb_checked_at = datetime('now'), "
            "art_checked_at = NULL WHERE id = ?",
            (sgdb_id, json.dumps(images, sort_keys=True) if images else None, game_id),
        )
        return len(images)

    def search_sgdb(self, title: str) -> list[dict]:
        with self._client_factory() as client:
            return SteamGridDB(self.config, client).search(title)

    def test_sgdb(self) -> str:
        with self._client_factory() as client:
            try:
                msg = SteamGridDB(self.config, client).test()
            except SteamGridDBError as exc:
                self._mark_sgdb("auth_error" if exc.auth else "error", str(exc))
                raise
        self._mark_sgdb("ok", msg)
        # Games looked up before the key worked may have art now.
        self.db.execute(
            "UPDATE games SET sgdb_checked_at = NULL, art_checked_at = NULL WHERE sgdb_images IS NULL"
        )
        return msg

    # -------------------------------------------------------------- admin
    def refresh(self) -> None:
        """Look again at every game: details from the stores and any missing pictures."""
        self.db.execute(
            "UPDATE games SET store_checked_at = NULL, art_checked_at = NULL, sgdb_checked_at = NULL"
        )

    def pending(self) -> int:
        row = self.db.one(
            "SELECT COUNT(*) AS n FROM games WHERE art_checked_at IS NULL OR store_checked_at IS NULL"
        )
        return row["n"] if row else 0
