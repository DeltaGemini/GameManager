"""The web UI: library, game page, 'Do I own it?', duplicates, sync and settings."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from . import __version__, pick, protondb
from .art.service import NO_PICTURE, PICK_KINDS, SGDB_KEY, SOURCE_LABELS, offer_for
from .art.steamgriddb import CREDENTIALS as SGDB_CREDENTIALS
from .art.steamgriddb import SteamGridDBError
from .art.store import KINDS as ART_KINDS
from .backup import MIN_PASSPHRASE, BackupError, BackupService
from .config import Config, load_config
from .db import Database
from .icons import shop_icon, store_icon
from .importers import IMPORTERS, PLANNED, SOURCE_ORDER, extra_defaults, source_info
from .importers.base import Credential, ImporterError
from .importers.files import TEMPLATE_CSV, FileImporter, ListError, parse_list
from .importers.login import LoginImporter
from .library import (
    DECADE_KEYS,
    DECADES,
    MANUAL_PREFIX,
    PLAY_STATUS_KEYS,
    PLAY_STATUSES,
    RATING_KEYS,
    RATINGS,
    Game,
    day,
    hours,
)
from .matching import loose_key, strict_key
from .metadata.igdb import CREDENTIALS as IGDB_CREDENTIALS
from .metadata.igdb import to_metadata
from .netguard import HomeNetworkMiddleware
from .notify import CREDENTIALS as NTFY_CREDENTIALS
from .notify import (
    DIGEST_DAY_SETTING,
    DIGEST_MODE_IDS,
    DIGEST_MODES,
    DIGEST_SETTING,
    DIGEST_TIME_SETTING,
    LAST_DIGEST_SETTING,
    NOTIFY_KEY,
    URGENT_SETTING,
    WEEKDAYS,
    NotifyError,
)
from .notify import KINDS as NTFY_KINDS
from .notify import KINDS_SETTING as NTFY_KINDS_SETTING
from .prices.regions import REGIONS, money
from .prices.service import HOURS as PRICE_HOURS
from .prices.service import PRICES_KEY
from .prices.service import STORES as PRICE_STORES
from .prices.sources import ITAD_KEY, SourceError
from .settings_store import schedule_zone, server_zone, valid_zone, zone_groups
from .stats import library_stats
from .sync import ART_KEY, META_KEY, SyncService, unexpected

HERE = Path(__file__).parent
STATUS = {
    "ok": ("ok", "OK"),
    "never": ("idle", "NOT SYNCED"),
    "error": ("err", "ERROR"),
    "auth_error": ("err", "CHECK CREDENTIALS"),
    "off": ("off", "OFF"),
    "setup": ("warn", "NEEDS SETUP"),
    "planned": ("off", "PLANNED"),
    "manual": ("idle", "MANUAL"),
    "busy": ("busy", "SYNCING"),
}
GROUPS = [("pc", "PC STORES"), ("console", "CONSOLES"), ("retro", "RETRO")]
MANUAL_SOURCES = ["switch", "psn", "xbox", "steam", "epic", "gog", "ubi", "ea"]

# The header's page tabs, with RetroManager-style emoji icons: (key, href, label, icon)
NAV = [
    ("library", "/", "Library", "🎮"),
    ("check", "/check", "Do I own it?", "🔎"),
    ("dupes", "/duplicates", "Duplicates", "👯"),
    ("sync", "/sync", "Sync", "🔄"),
    ("settings", "/settings", "Settings", "⚙️"),
]
ICON_SPRITE = f"/static/icons/stores.svg?v={__version__}"  # store icons (scripts/make_store_icons.py)
VIEWS = ("list", "covers")
PAGE = 200  # games drawn at a time in the Library
# Settings sections that are not integrations.
log = logging.getLogger("gamemanager.web")

PAGE_SECTIONS = ("appearance", "general", "collections", "notifications", "art", "prices", "linux", "backup")
ITAD_CREDENTIAL = Credential(
    "API key",
    ITAD_KEY,
    hint="Free: sign in at isthereanydeal.com, then Settings > API keys > register an app.",
)
MAX_VALUE = 2048


def connector_fields() -> dict[str, dict[str, Credential]]:
    """Values each integration takes from Settings (or the env file), by integration key."""
    fields = {
        key: {c.env: c for c in cls.credentials}
        for key, cls in IMPORTERS.items()
        if cls.setup == "env" and cls.credentials
    }
    fields[META_KEY] = {c.env: c for c in IGDB_CREDENTIALS}
    return fields


def check_value(cred: Credential, value: str) -> str | None:
    """Return a plain reason the value can't be used, or None. Never echoes the value."""
    if len(value) > MAX_VALUE:
        return f"{cred.label} is too long."
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return f"{cred.label} has a line break or control character in it."
    if cred.kind == "url":
        parts = urlsplit(value if "://" in value else "http://" + value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return f"{cred.label} must be an http:// or https:// address."
    if cred.kind == "pin" and not re.fullmatch(r"[0-9]{4,8}", value):
        return f"{cred.label} must be 4 to 8 digits."
    if cred.kind == "path" and not value.startswith("/"):
        return f"{cred.label} must be a full path inside the container, starting with /."
    return None


MANIFEST = {
    "name": "GameManager",
    "short_name": "GameManager",
    "description": "Your game library, every store in one place",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": "#0a0e27",
    "theme_color": "#0f1535",
    "icons": [
        {"src": "/static/app-icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/app-icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/static/app-icons/icon.svg", "sizes": "any", "type": "image/svg+xml"},
    ],
}


def create_app(config: Config | None = None, service: SyncService | None = None) -> FastAPI:
    cfg = config or load_config()
    if service is None:
        service = SyncService(cfg, Database(cfg.db_path))
    lib = service.library
    settings = service.settings
    prices = service.prices
    FIELDS = connector_fields()
    INTEGRATION_KEYS = SOURCE_ORDER + [META_KEY]
    SETTINGS_KEYS = list(PAGE_SECTIONS) + INTEGRATION_KEYS
    backups = BackupService(cfg, service.db, service.art_store)
    backups.cleanup()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if cfg.scheduler_enabled:
            service.start()
        yield
        service.stop()

    app = FastAPI(
        title="GameManager",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(HomeNetworkMiddleware, networks=cfg.allowed_networks)

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception):
        """Anything not caught on the way: the traceback goes to the container
        log (uvicorn prints it after this), and the page says what happened
        instead of a bare "Internal Server Error". A form in Settings goes back
        to its section with the message."""
        parts = request.url.path.strip("/").split("/")
        if request.method == "POST" and parts[0] == "settings":
            section = next((p for p in parts[1:] if p in SETTINGS_KEYS), None)
            params = {"i": section} if section else {}
            return redirect("/settings", f"Something went wrong. {unexpected(exc)}", test="err", **params)
        return PlainTextResponse(f"Something went wrong. {unexpected(exc)}", status_code=500)

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    # Store icons, for every template including fragments drawn on their own
    templates.env.globals.update(store_icon=store_icon, shop_icon=shop_icon, icon_href=ICON_SPRITE)
    templates.env.filters["when"] = lambda value: when(value, schedule_zone(settings))
    templates.env.filters["until"] = lambda value: until(value, schedule_zone(settings))
    templates.env.filters["hours"] = hours
    templates.env.filters["day"] = day
    app.state.service = service

    # ----------------------------------------------------------- helpers
    def integration_status(key: str) -> str:
        if key == META_KEY:
            if not settings.get("metadata_enabled"):
                return "off"
            if not service.igdb().is_configured():
                return "setup"
            return service.state(key)["status"]
        if key in PLANNED:
            return "planned"
        if not settings.integration(key)["enabled"]:
            return "off"
        if service.is_running(key):
            return "busy"
        imp = service.importer(key)
        if not imp.is_configured():
            return imp.unconfigured_status
        return service.state(key)["status"]

    def needs_attention() -> int:
        return sum(
            1 for k in list(IMPORTERS) + [META_KEY] if integration_status(k) in {"error", "auth_error"}
        )

    def render(request: Request, name: str, **ctx) -> HTMLResponse:
        ctx.setdefault("msg", request.query_params.get("msg", "")[:600])
        q = request.query_params
        ctx.setdefault("msg_err", q.get("mt") == "err" or q.get("test") == "err")
        attention = needs_attention()
        busy = any(service.is_running(k) for k in IMPORTERS)
        base = {
            "request": request,
            "nav": NAV,
            "dupe_count": lib.duplicate_count(),
            "header_state": "busy" if busy else ("warn" if attention else "ok"),
            "header_text": "Syncing…"
            if busy
            else (
                f"{attention} integration{'s' if attention != 1 else ''} need attention"
                if attention
                else "All integrations OK"
            ),
            "src": source_info,
            "version": __version__,
        }
        base.update(ctx)
        return templates.TemplateResponse(request, name, base)

    def redirect(path: str, msg: str = "", err: bool = False, **params) -> RedirectResponse:
        """``err`` marks the message as a problem, so it shows a warning, not a tick."""
        if msg:
            params["msg"] = msg
            if err:
                params["mt"] = "err"
        qs = (("&" if "?" in path else "?") + urlencode(params)) if params else ""
        return RedirectResponse(path + qs, status_code=303)

    def kind_label(g: Game) -> str:
        return (g.system or ("PC" if "pc" in g.groups else "CONSOLE")).upper()

    def tile(
        g: Game,
        dlc_counts: dict[int, int],
        show_dlc: bool,
        href: str,
        price: str = "",
        linux_on: bool = False,
    ) -> dict:
        where = g.system or ("PC" if "pc" in g.groups else "Console")
        return {
            "game": g,
            "pal": g.id % 10,
            "kind_label": kind_label(g),
            "sub": " · ".join(x for x in (g.genre, where, g.developer) if x),
            "copies": len(g.owned_sources),
            "dlc": dlc_counts.get(g.id, 0) if show_dlc else 0,
            "href": href,
            "price": price,
            # Only a real rating gets a badge in the list; the game page says the rest.
            "linux": g.proton if linux_on and g.proton is not None and g.proton.rated else None,
        }

    def price_view(pr: dict, mode: str, again: str, again_frag: str, mine: dict | None = None) -> dict:
        return {
            "pr": pr,
            "mode": mode,
            "mine": mine or {},
            "again": again,
            "again_frag": again_frag,
            "region_label": prices.region.label,
        }

    def game_prices(g: Game, fetch: bool = False, force: bool = False) -> dict | None:
        """A library game's prices: looked up when asked for, otherwise only what is kept."""
        if fetch:
            pr = prices.lookup_game(g, force=force)
        else:
            pr = prices.cached(f"g:{g.id}")
            if pr is None or pr.get("query") != g.title:
                return None
        return price_view(pr, "game", f"/game/{g.id}?prices=1&refresh=1", f"/prices?game={g.id}&refresh=1")

    def library_matches(pr: dict) -> dict:
        """For each game a search found: is it in the library, owned or on a wishlist?"""
        wanted = {x["key"] for x in pr.get("games", [])}
        if not wanted:
            return {}
        out: dict[str, dict] = {}
        for g in lib.all_games():
            k = loose_key(g.title) or strict_key(g.title)
            if k in wanted and (k not in out or (g.owned and not out[k]["owned"])):
                where = ", ".join(
                    dict.fromkeys(
                        c["text"] if c["text"].startswith("RM - ") else source_info(c["key"])["label"]
                        for c in g.chips
                    )
                )
                out[k] = {"id": g.id, "owned": g.owned, "where": where}
        return out

    def search_prices(q: str, fetch: bool = False, force: bool = False) -> dict | None:
        q = " ".join(q.split())
        if len(q) < 2:
            return None
        if fetch:
            pr = prices.lookup(q, force=force)
        else:
            pr = prices.cached("q:" + (loose_key(q) or strict_key(q)))
            if pr is None:
                return None
        enc = urlencode({"q": q})
        return price_view(
            pr, "search", f"/check?{enc}&prices=1&refresh=1", f"/prices?{enc}&refresh=1", library_matches(pr)
        )

    def detail_context(g: Game, back: Callable[[int], str], want_prices: str = "") -> dict:
        show_dlc = bool(settings.get("show_dlc"))
        links = []
        for e in g.entries:
            info = source_info(e["source"])
            is_manual = e["external_id"].startswith(MANUAL_PREFIX)
            if e["source"] == "retro":
                label, sub = "Open in RetroManager", e["platform"] or "Retro library"
            else:
                label = info["label"]
                sub = ("Wishlist" if e["status"] == "wishlist" else "Owned") + (
                    " · added by hand" if is_manual else ""
                )
            links.append(
                {
                    "entry": e,
                    "info": info,
                    "label": label,
                    "sub": sub,
                    "manual": is_manual,
                    "url": e["store_url"],
                }
            )
        parent = lib.get(g.parent_id) if g.parent_id else None
        titles = {(e["title"], source_info(e["source"])["label"]) for e in g.entries}
        return {
            "g": g,
            "pal": g.id % 10,
            "links": links,
            "parent": parent,
            "parent_href": back(parent.id) if parent else "",
            "similar": similar_view(g, back),
            "igdb_on": bool(settings.get("metadata_enabled")) and service.igdb().is_configured(),
            "dlc": lib.dlc_for(g.id) if show_dlc else [],
            "dlc_quiet": [source_info(s)["label"] for s in lib.dlc_quiet_sources(g)] if show_dlc else [],
            "dlc_reporting": [source_info(s)["label"] for s in lib.dlc_reporting_sources(g)]
            if show_dlc
            else [],
            "merged": sorted(titles) if len({t for t, _ in titles}) > 1 else [],
            "kind_label": kind_label(g),
            # Prices are for games not owned yet; only looked up when asked for.
            "prices": game_prices(g, fetch=bool(want_prices), force=want_prices == "refresh")
            if g.wishlist_only
            else None,
            "alert": alert_view(g) if g.wishlist_only else None,
            "play_statuses": PLAY_STATUSES,
            "all_collections": lib.collections(),
            "linux": linux_view(g),
        }

    def linux_view(g: Game) -> dict | None:
        """The game page's Linux line: PC games only, while ProtonDB is switched on."""
        if not service.protondb.enabled or "pc" not in g.groups or g.kind != "game":
            return None
        return {
            "r": g.proton,
            "filter_href": "/?" + urlencode({"linux": g.proton.tier})
            if g.proton is not None and g.proton.rated
            else "",
        }

    def similar_view(g: Game, back: Callable[[int], str]) -> list[dict]:
        """IGDB's similar games: a link to the game in your library, else to "Do I own it?"."""
        mine = lib.by_igdb_ids([i for i, _ in g.similar])
        return [
            {
                "name": name,
                "href": back(mine[i]) if i in mine else "/check?" + urlencode({"q": name}),
                "mine": i in mine,
            }
            for i, name in g.similar
        ]

    def alert_view(g: Game) -> dict:
        a = service.price_alerts.get(g.id)
        cur = prices.region.currency
        return {
            "set": a is not None,
            "target": f"{a['target']:.2f}" if a else "",
            "text": money(a["target"], a["currency"], cur) if a else "",
            "currency": cur,
            "other_currency": bool(a and a["currency"] != cur),
            "notified": money(a["notified_price"], a["currency"], cur)
            if a and a["notified_price"] is not None
            else "",
            "notify_on": service.notifier.configured and service.notifier.wants("price"),
        }

    # ------------------------------------------------------------ routes
    @app.get("/media/{game_id}/{kind}")
    def media(game_id: int, kind: str, n: int = 0, v: str = "", size: str = ""):
        """A picture kept in the data volume. With ?v= the address changes whenever
        the picture does, so browsers may keep it for a year. size=thumb asks for
        a cover's small copy."""
        if kind not in ART_KINDS or not 0 <= n <= 9:
            raise HTTPException(404)
        if size == "thumb" and kind == "cover" and n == 0:
            path = service.art_store.thumb(game_id)
        else:
            path = service.art_store.path(game_id, kind, n)
        if path is None or not path.is_file():
            raise HTTPException(404)
        cache = "public, max-age=31536000, immutable" if v else "public, max-age=86400"
        return FileResponse(path, media_type="image/webp", headers={"Cache-Control": cache})

    # ------------------------------------------------- change pictures
    KIND_TITLES = {
        "cover": ("Cover", "The box, shown in the covers view and on the game page."),
        "hero": ("Banner", "The wide picture across the top of the game page."),
        "logo": ("Logo", "Shown over the banner."),
        "header": ("List picture", "The wide picture behind the game's row in the list view."),
        "screenshot": ("Screenshots", "Up to 4, at the bottom of the game page."),
    }

    def source_label(key: str) -> str:
        return SOURCE_LABELS.get(key) or source_info(key)["label"]

    def game_or_404(game_id: int) -> Game:
        g = lib.get(game_id)
        if g is None or not g.entries:
            raise HTTPException(404, "Game not found")
        return g

    @app.get("/game/{game_id}/art", response_class=HTMLResponse)
    def art_page(request: Request, game_id: int, q: str = ""):
        """Pick each kind of picture by hand, from what every source offers."""
        g = game_or_404(game_id)
        offers = service.art.offers(g.id)
        chosen = service.art.choices(g.id)
        rows = []
        for kind in PICK_KINDS:
            current = g.screenshots[0] if kind == "screenshot" and g.screenshots else g.picture(kind)
            title, hint = KIND_TITLES[kind]
            rows.append(
                {
                    "kind": kind,
                    "title": title,
                    "hint": hint,
                    "current": current,
                    "current_label": source_label(current.source) if current else "",
                    "chosen": chosen.get(kind),
                    "chosen_label": source_label(chosen[kind])
                    if chosen.get(kind) not in (None, NO_PICTURE)
                    else "",
                    "offers": [
                        {
                            "source": src,
                            "label": source_label(src),
                            "preview": f"/game/{g.id}/art/preview?"
                            + urlencode({"source": src, "kind": kind}),
                            "in_use": bool(current and current.source == src),
                        }
                        for src, images in offers
                        if offer_for(images, kind)
                    ],
                }
            )
        search = None
        if q.strip():
            search = {"q": q.strip()[:100], "igdb": [], "sgdb": [], "errors": []}
            igdb = service.igdb()
            if igdb.is_configured():
                try:
                    for r in igdb.search(search["q"]):
                        try:
                            meta = to_metadata(r)
                        except (KeyError, TypeError, ValueError):
                            continue
                        search["igdb"].append(
                            {"id": meta.igdb_id, "name": r.get("name") or "?", "year": meta.year}
                        )
                except ImporterError as exc:
                    search["errors"].append(f"IGDB: {exc}")
            if service.art.sgdb_usable:
                try:
                    search["sgdb"] = service.art.search_sgdb(search["q"])
                except SteamGridDBError as exc:
                    search["errors"].append(f"SteamGridDB: {exc}")
            search["none_configured"] = not igdb.is_configured() and not service.art.sgdb_usable
        return render(
            request,
            "art.html",
            page="library",
            g=g,
            rows=rows,
            search=search,
            can_store=service.art_store.available,
            no_picture=NO_PICTURE,
        )

    @app.get("/game/{game_id}/art/preview")
    def art_preview(game_id: int, source: str = "", kind: str = ""):
        if kind not in PICK_KINDS:
            raise HTTPException(404)
        path = service.art.preview(game_id, source, kind)
        if path is None or not path.is_file():
            raise HTTPException(404)
        return FileResponse(
            path, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"}
        )

    @app.post("/game/{game_id}/art/pick")
    def art_pick(game_id: int, kind: str = Form(...), source: str = Form(...)):
        g = game_or_404(game_id)
        if kind not in PICK_KINDS:
            raise HTTPException(400, "Unknown kind of picture")
        if not service.art_store.available:
            return redirect(f"/game/{g.id}/art", "GameManager has no data folder to keep pictures in.")
        return redirect(f"/game/{g.id}/art", service.art.pick(g.id, kind, source))

    @app.post("/game/{game_id}/art/auto")
    def art_auto(game_id: int, kind: str = Form(...)):
        g = game_or_404(game_id)
        if kind not in PICK_KINDS:
            raise HTTPException(400, "Unknown kind of picture")
        service.art.automatic(g.id, kind)
        if service.art.enabled:
            service.run_in_background(service.fetch_art)
        return redirect(
            f"/game/{g.id}/art", "Back to automatic. The picture is fetched again in the background."
        )

    @app.post("/game/{game_id}/art/match")
    def art_match(game_id: int, source: str = Form(...), match_id: int = Form(...), q: str = Form("")):
        g = game_or_404(game_id)
        try:
            if source == "igdb":
                meta = service.igdb().game(match_id)
                if meta is None:
                    return redirect(f"/game/{g.id}/art", "IGDB has no such game.", q=q)
                service.art.match_igdb(g.id, meta)
                msg = f"Now using IGDB's pictures of that game: {len(meta.images)} offered."
            elif source == "steamgriddb" and service.art.sgdb_usable:
                n = service.art.match_sgdb(g.id, match_id)
                msg = f"Now using SteamGridDB's pictures of that game: {n} offered."
            else:
                raise HTTPException(400, "Unknown source")
        except (ImporterError, SteamGridDBError) as exc:
            return redirect(f"/game/{g.id}/art", str(exc), err=True, q=q)
        return redirect(f"/game/{g.id}/art", msg + " Pick them below.")

    # The browser tab's icon, where browsers look for it, and the home-screen app's details
    app_icons = HERE / "static" / "app-icons"

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(app_icons / "favicon.ico", media_type="image/x-icon")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return JSONResponse(MANIFEST, media_type="application/manifest+json")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    def library_page(
        request: Request,
        q: str = "",
        own: str = "owned",
        group: str = "all",
        src: list[str] | None = None,
        sort: str = "title",
        view: str = "list",
        selected: Game | None = None,
        n: int = PAGE,
        status: str = "",
        col: int | None = None,
        genre: str = "",
        decade: str = "",
        rating: int = 0,
        linux: str = "",
    ) -> HTMLResponse:
        src = src or []
        linux_on = service.protondb.enabled
        linux = linux if linux_on and linux in protondb.FILTER_KEYS else ""
        decade = decade if decade in DECADE_KEYS else ""
        rating = rating if rating in RATING_KEYS else 0
        genre = genre.strip()[:60]
        view = view if view in VIEWS else "list"
        status = status if status in PLAY_STATUS_KEYS or status in ("none", "unplayed") else ""
        cols = lib.collections()
        if col is not None and not any(c["id"] == col for c in cols):
            col = None
        games = lib.all_games()
        shown = lib.search(
            games,
            q=q,
            own=own,
            group=group,
            sources=src,
            sort=sort,
            status=status,
            collection=col,
            genre=genre,
            decade=decade,
            rating=rating,
            linux=linux,
        )
        # A big library is drawn a page at a time; "Show more" adds the next page.
        # The chosen game is always in what is drawn, so its row stays highlighted.
        n = max(PAGE, n - n % PAGE)
        if selected is not None:
            at = next((i for i, g in enumerate(shown) if g.id == selected.id), -1)
            if at >= n:
                n = (at // PAGE + 1) * PAGE
        owned = [g for g in games if g.owned]
        show_dlc = bool(settings.get("show_dlc"))
        counts = lib.dlc_counts()
        present = [s for s in SOURCE_ORDER if any(s in g.sources for g in games)]

        def link(**change) -> str:
            params = {
                "q": q,
                "own": own,
                "group": group,
                "src": src,
                "sort": sort,
                "view": view,
                "n": n,
                "status": status,
                "col": col,
                "genre": genre,
                "decade": decade,
                "rating": rating or None,
                "linux": linux,
            }
            if set(change) - {"game", "view", "n"}:
                params["n"] = PAGE  # other filters: start again at the top
            params.update(change)
            defaults = {"own": "owned", "group": "all", "sort": "title", "view": "list", "n": PAGE}
            params = {k: v for k, v in params.items() if v not in ("", [], None) and defaults.get(k) != v}
            return "/?" + urlencode(params, doseq=True) if params else "/"

        src_chips = []
        for s in SOURCE_ORDER:
            on = s in src
            mine = [g for g in games if s in g.sources]
            src_chips.append(
                {
                    "key": s,
                    "on": on,
                    "count": len(mine),
                    "owned": sum(1 for g in mine if s in g.owned_sources),
                    "wish": sum(1 for g in mine if s not in g.owned_sources),
                    "href": link(src=[x for x in src if x != s] if on else src + [s]),
                    "present": s in present,
                }
            )
        want = ""
        if request.query_params.get("prices"):
            want = "refresh" if request.query_params.get("refresh") else "yes"
        ctx = detail_context(selected, lambda pid: link(game=pid), want) if selected else {"g": None}
        drawn = shown[:n]
        price_text = prices.best_prices([g.id for g in drawn if g.wishlist_only])
        return render(
            request,
            "library.html",
            page="library",
            q=q,
            own=own,
            group=group,
            src_sel=src,
            sort=sort,
            view=view,
            tiles=[
                tile(g, counts, show_dlc, link(game=g.id), price_text.get(g.id, ""), linux_on) for g in drawn
            ],
            prices_running=service.is_running(PRICES_KEY),
            more={
                "next": min(PAGE, len(shown) - n),
                "href": link(n=n + PAGE, game=selected.id if selected else None) + (f"#g-{shown[n].id}"),
            }
            if len(shown) > n
            else None,
            summary={
                "owned": len(owned),
                "sources": len({s for g in owned for s in g.owned_sources}),
                "wish": len(games) - len(owned),
                "shown": len(shown),
            },
            own_chips=[
                (k, label, link(own=k))
                for k, label in [("owned", "Owned"), ("wish", "Wishlist"), ("all", "Both")]
            ],
            group_chips=[
                (k, label, link(group=k))
                for k, label in [
                    ("all", "Everything"),
                    ("pc", "PC stores"),
                    ("console", "Consoles"),
                    ("retro", "Retro"),
                ]
            ],
            src_chips=src_chips,
            status=status,
            col=col,
            status_chips=[
                (k, label, link(status=k)) for k, label in [("", "Any"), *PLAY_STATUSES, ("none", "Not set")]
            ],
            collections=[
                {**c, "on": c["id"] == col, "href": link(col=None if c["id"] == col else c["id"])}
                for c in cols
            ],
            genre=genre,
            decade=decade,
            rating=rating,
            genre_options=lib.genre_counts(games),
            decade_options=DECADES,
            rating_options=RATINGS,
            has_ratings=any(g.rating is not None for g in games),
            linux_sel=linux,
            linux_on=linux_on,
            linux_options=protondb.FILTERS,
            all_sources_href=link(src=[]),
            list_href=link(view="list", game=selected.id if selected else None),
            covers_href=link(view="covers", game=selected.id if selected else None),
            close_href=link(),
            has_filters=bool(
                q
                or src
                or group != "all"
                or own != "owned"
                or status
                or col is not None
                or genre
                or decade
                or rating
                or linux
            ),
            empty_library=not games,
            **ctx,
        )

    @app.get("/", response_class=HTMLResponse)
    def library(
        request: Request,
        q: str = "",
        own: str = "owned",
        group: str = "all",
        src: list[str] = Query(default=[]),
        sort: str = "title",
        view: str = "list",
        game: int | None = None,
        n: int = PAGE,
        status: str = "",
        col: int | None = None,
        genre: str = "",
        decade: str = "",
        rating: str = "",
        linux: str = "",
    ):
        selected = lib.get(game) if game is not None else None
        if selected is not None and not selected.entries:
            selected = None
        return library_page(
            request,
            q,
            own,
            group,
            src,
            sort,
            view,
            selected,
            n,
            status,
            col,
            genre,
            decade,
            int(rating) if rating.isdigit() else 0,
            linux,
        )

    @app.get("/game/{game_id}", response_class=HTMLResponse)
    def game_page(request: Request, game_id: int):
        """A game's own address: the Library with that game chosen."""
        g = lib.get(game_id)
        if g is None or not g.entries:
            raise HTTPException(404, "Game not found")
        return library_page(request, selected=g)

    @app.post("/game/{game_id}/status")
    def play_status(game_id: int, status: str = Form("")):
        g = game_or_404(game_id)
        lib.set_play_status(g.id, status or None)
        label = dict(PLAY_STATUSES).get(status)
        return redirect(f"/game/{g.id}", f"Marked as {label}." if label else "Status cleared.")

    @app.post("/game/{game_id}/dlc")
    def dlc_mark(game_id: int, name: str = Form(""), owned: str = Form("")):
        """Say you own a DLC the store can't report (or undo it)."""
        g = game_or_404(game_id)
        if not lib.set_dlc_owned(g.id, name, owned == "1"):
            return redirect(f"/game/{g.id}", "That isn't a DLC listed for this game.")
        return redirect(
            f"/game/{g.id}", f"Marked “{name}” as owned." if owned == "1" else f"“{name}” unmarked."
        )

    @app.post("/game/{game_id}/collections")
    async def game_collections(game_id: int, request: Request):
        g = game_or_404(game_id)
        form = await request.form()
        chosen = set()
        for v in form.getlist("col"):
            try:
                chosen.add(int(str(v)))
            except ValueError:
                continue
        new = str(form.get("new") or "").strip()
        if new:
            try:
                chosen.add(lib.add_collection(new))
            except ValueError as exc:
                return redirect(f"/game/{g.id}", f"Not saved: {exc}", err=True)
        lib.set_collections(g.id, chosen)
        return redirect(f"/game/{g.id}", "Collections saved.")

    @app.post("/collections")
    def collection_add(name: str = Form("")):
        try:
            lib.add_collection(name)
        except ValueError as exc:
            return redirect("/settings", f"Not made: {exc}", err=True, i="collections")
        return redirect("/settings", "Collection made. Add games to it from their page.", i="collections")

    @app.post("/collections/{collection_id}")
    def collection_edit(collection_id: int, name: str = Form(""), action: str = Form("rename")):
        c = lib.collection(collection_id)
        if c is None:
            raise HTTPException(404, "No such collection")
        if action == "delete":
            lib.delete_collection(collection_id)
            return redirect(
                "/settings", f"Deleted {c['name']}. Its games stay in the library.", i="collections"
            )
        try:
            lib.rename_collection(collection_id, name)
        except ValueError as exc:
            return redirect("/settings", f"Not renamed: {exc}", err=True, i="collections")
        return redirect("/settings", "Renamed.", i="collections")

    @app.post("/game/{game_id}/price-alert")
    def price_alert(game_id: int, target: str = Form(""), action: str = Form("save")):
        g = game_or_404(game_id)
        if action == "remove":
            service.price_alerts.remove(g.id)
            return redirect(f"/game/{g.id}", "Price alert removed.")
        if not g.wishlist_only:
            return redirect(f"/game/{g.id}", "Price alerts are for wishlist games.")
        amount = parse_amount(target)
        if amount is None:
            return redirect(f"/game/{g.id}", "Not saved: type a price like 9.99.")
        service.price_alerts.set(g.id, amount, prices.region.currency)
        text = money(amount, prices.region.currency, prices.region.currency)
        msg = f"You'll be told when it costs less than {text}."
        if not service.notifier.configured:
            msg += " Set up Settings › Notifications to get the alert on your phone."
        cached = prices.cached(f"g:{g.id}")
        if cached and cached.get("query") == g.title:
            service._price_checked(g, cached)
        return redirect(f"/game/{g.id}", msg)

    @app.post("/game/{game_id}/entries/{entry_id}/delete")
    def delete_manual(game_id: int, entry_id: int):
        g = lib.get(game_id)
        entry = next((e for e in (g.entries if g else []) if e["id"] == entry_id), None)
        if entry is None or not entry["external_id"].startswith(MANUAL_PREFIX):
            raise HTTPException(400, "Only entries added by hand can be removed here.")
        lib.remove_entry(entry_id)
        if lib.get(game_id):
            return redirect(f"/game/{game_id}", "Removed.")
        return redirect("/", "Removed.")

    def check_payload(q: str) -> dict:
        hits, suggest = lib.check(q)

        def names(g) -> list[str]:
            out = []
            for c in g.owned_chips if g.owned else g.chips:
                label = c["text"] if c["text"].startswith("RM - ") else source_info(c["key"])["label"]
                if label not in out:
                    out.append(label)
            return out

        return {
            "query": q,
            "hits": [
                {
                    "id": g.id,
                    "title": g.title,
                    "owned": g.owned,
                    "sources": names(g),
                    "copies": len(g.owned_sources),
                }
                for g in hits
            ],
            "suggest": [{"id": g.id, "title": g.title} for g in suggest],
            "none": len((q or "").strip()) >= 2 and not hits,
        }

    @app.get("/check", response_class=HTMLResponse)
    def check_page(request: Request, q: str = "", prices: str = "", refresh: str = ""):
        result = check_payload(q)
        try:
            found = search_prices(q, fetch=bool(prices), force=bool(refresh))
        except SourceError as exc:
            found, result["price_error"] = None, str(exc)
        return render(
            request,
            "check.html",
            page="check",
            result=result,
            prices=found,
            # Nothing in the library matches and nothing is kept: the page asks the stores by itself.
            auto_prices=bool(result["none"] and found is None and len(q.strip()) >= 3),
        )

    @app.get("/stats", response_class=HTMLResponse)
    def stats_page(request: Request):
        dlc = service.db.one(
            "SELECT COUNT(DISTINCT g.id) AS n FROM games g JOIN entries e ON e.game_id = g.id "
            "WHERE g.kind = 'dlc' AND e.status = 'owned'"
        )
        data = library_stats(lib.all_games(), dlc["n"] if dlc else 0, lib.duplicate_count())
        cols = lib.collections()
        return render(request, "stats.html", page="library", s=data, cols=cols)

    @app.get("/pick", response_class=HTMLResponse)
    def pick_page(
        request: Request,
        src: str = "",
        system: str = "",
        genre: str = "",
        status: str = pick.OPEN,
        col: str = "",
        skip: int | None = None,
        go: str = "",
    ):
        games = lib.all_games()
        opts = pick.options(games)
        cols = lib.collections()
        f = pick.Filters(
            src=src if src in dict(opts["sources"]) else "",
            system=system if system in opts["systems"] else "",
            genre=genre if genre in opts["genres"] else "",
            status=status if status in (pick.OPEN, "", "none", "unplayed", *PLAY_STATUS_KEYS) else pick.OPEN,
            col=int(col) if col.isdigit() and any(c["id"] == int(col) for c in cols) else None,
        )
        chosen, pool = (
            pick.choose(games, f, skip=skip) if go else (None, sum(pick.matches(g, f) for g in games))
        )
        params = {"src": f.src, "system": f.system, "genre": f.genre, "status": f.status, "col": f.col or ""}
        again = {k: v for k, v in params.items() if v not in ("", None)}
        if f.status == "":
            again["status"] = ""
        again["go"] = "1"
        if chosen:
            again["skip"] = chosen.id
        return render(
            request,
            "pick.html",
            page="library",
            f=f,
            opts=opts,
            cols=cols,
            statuses=[
                (pick.OPEN, "Not finished"),
                ("", "Any"),
                *PLAY_STATUSES,
                ("none", "Not set"),
                ("unplayed", "Never played"),
            ],
            chosen=chosen,
            tile=tile(chosen, lib.dlc_counts(), bool(settings.get("show_dlc")), f"/game/{chosen.id}")
            if chosen
            else None,
            pool=pool,
            asked=bool(go),
            again_href="/pick?" + urlencode(again),
        )

    @app.get("/prices", response_class=HTMLResponse)
    def price_fragment(request: Request, q: str = "", game: int | None = None, refresh: str = ""):
        """Just the prices, for the page to put in place without reloading."""
        if game is not None:
            g = game_or_404(game)
            view = game_prices(g, fetch=True, force=bool(refresh))
        else:
            view = search_prices(q[:200], fetch=True, force=bool(refresh))
            if view is None:
                return HTMLResponse("")
        return templates.TemplateResponse(request, "_prices.html", view)

    @app.get("/api/prices")
    def price_api(q: str = "", game: int | None = None, refresh: str = ""):
        if game is not None:
            pr = prices.lookup_game(game_or_404(game), force=bool(refresh))
        elif len(q.strip()) >= 2:
            pr = prices.lookup(q[:200], force=bool(refresh))
        else:
            raise HTTPException(400, "Give q (a title) or game (a library game's id).")
        return JSONResponse(pr)

    @app.post("/prices/wishlist")
    def wishlist_prices(back: str = Form("/?own=wish"), force: str = Form("")):
        if service.is_running(PRICES_KEY):
            return redirect(_safe_back(back, "/?own=wish"), "Already checking wishlist prices.")
        service.run_in_background(lambda: service.refresh_wishlist_prices(force=bool(force)))
        return redirect(
            _safe_back(back, "/?own=wish"),
            "Checking wishlist prices in the background. Each game's cheapest price shows in the Library as it comes in.",
        )

    @app.get("/api/check")
    def check_api(q: str = ""):
        return JSONResponse(check_payload(q))

    @app.get("/duplicates", response_class=HTMLResponse)
    def duplicates(request: Request):
        return render(
            request,
            "duplicates.html",
            page="dupes",
            pairs=lib.duplicate_pairs(),
            merges=lib.recent_merges(),
            separate=lib.kept_separate(),
        )

    @app.post("/duplicates/merge")
    def merge(keep: int = Form(...), drop: int = Form(...)):
        if not lib.merge(keep, drop):
            return redirect("/duplicates", "Those games no longer exist.")
        g = lib.get(keep)
        return redirect(
            "/duplicates", f"Merged. {g.title} now shows {len(g.sources)} badges." if g else "Merged."
        )

    @app.post("/duplicates/separate")
    def separate(a: int = Form(...), b: int = Form(...)):
        lib.keep_separate(a, b)
        return redirect("/duplicates", "Kept separate. This pair will not be suggested again.")

    @app.post("/duplicates/undo")
    def undo_merge(merge: int = Form(...)):
        _, msg = lib.undo_merge(merge)
        return redirect("/duplicates", msg)

    @app.post("/duplicates/allow")
    def allow_pair(a: int = Form(...), b: int = Form(...)):
        lib.allow_pair_again(a, b)
        return redirect("/duplicates", "Done. If the two still look alike, they are offered again below.")

    def integration_view(key: str) -> dict:
        status = integration_status(key)
        cls, state = STATUS.get(status, STATUS["never"])
        if key == META_KEY:
            info = {"label": "Metadata (IGDB)", "color": "#C9CEDA", "short": "META", "group": "meta"}
            method = "IGDB, for covers, descriptions, release years, developers and DLC lists. Results are kept in the library database."
            creds = IGDB_CREDENTIALS
            planned = False
            importer = None
        elif key in IMPORTERS:
            importer = service.importer(key)
            info = source_info(key)
            method = importer.method
            creds = importer.credentials
            planned = False
        else:
            importer = None
            p = PLANNED[key]
            info = source_info(key)
            method = p.method
            creds = ()
            planned = True
        st = service.state(key)
        rejected = st["status"] == "auth_error"
        cred_rows = []
        editable = key in FIELDS
        for c in creds:
            where = cfg.source(c.env)
            if where:
                cstate = ("err", "EXPIRED OR REJECTED") if rejected else ("ok", "SET")
            else:
                cstate = ("off", "NOT SET") if c.optional else ("err", "MISSING")
            cred_rows.append(
                {
                    "label": c.label,
                    "env": c.env,
                    "cls": cstate[0],
                    "state": cstate[1],
                    "source": where,
                    "kind": c.kind,
                    "hint": c.hint,
                    "optional": c.optional,
                    "editable": editable,
                }
            )
        login = None
        upload = None
        if isinstance(importer, LoginImporter):
            connected = importer.is_configured()
            if connected:
                cstate = ("err", "EXPIRED OR REJECTED") if rejected else ("ok", "SET")
            else:
                cstate = ("err", "MISSING")
            cred_rows.append(
                {
                    "label": f"{importer.store_name} login",
                    "env": "kept in the server's data volume",
                    "cls": cstate[0],
                    "state": cstate[1],
                    "editable": False,
                }
            )
            login = {
                "url": importer.login_url(),
                "steps": importer.login_steps,
                "button": importer.login_button,
                "paste_label": importer.paste_label,
                "device": getattr(importer, "supports_device_code", lambda: False)(),
                "device_steps": getattr(importer, "device_steps", ()),
                "pending": getattr(importer, "device_pending", lambda: None)(),
                "connected": connected,
                "expired": connected and rejected,
                "storage": importer.vault.available,
            }
        elif isinstance(importer, FileImporter):
            doc = importer.stored()
            upload = {
                "uploaded_at": doc.get("uploaded_at") if doc else None,
                "rows": len(doc.get("rows") or []) if doc else 0,
                "file_type": doc.get("file_type") if doc else None,
                "how": importer.how_to_list,
                "storage": importer.vault.available,
            }
        opts = settings.integration(key, extra_defaults(key))
        extras = [
            {"name": o.name, "label": o.label, "hint": o.hint, "on": opts[o.name]}
            for o in (importer.extra_options if importer else ())
        ]
        return {
            "key": key,
            "info": info,
            "method": method,
            "status_cls": cls,
            "status": state,
            "planned": planned,
            "creds": cred_rows,
            "editable": editable,
            "opts": opts,
            "extras": extras,
            "state": st,
            "manual": key == "switch",
            "setup": importer.setup if importer else None,
            "login": login,
            "upload": upload,
            "notes": importer.notes if importer else (),
            "supports_wishlist": bool(importer and importer.supports_wishlist),
            "supports_dlc": bool(importer and importer.supports_dlc) or key == META_KEY,
            "configured": (
                service.igdb().is_configured()
                if key == META_KEY
                else bool(importer and importer.is_configured())
            ),
            "count": lib.source_count(key) if key != META_KEY else None,
            "phase": PLANNED[key].phase if key in PLANNED else None,
        }

    def health_view(key: str) -> dict:
        """Sync health for one store or IGDB: last success, last failure (kept
        after a later success), failures in a row, login expiry and recent runs.
        Times and messages only: never a token, key or account id."""
        status = integration_status(key)
        st = service.state(key)
        login = None
        if key in IMPORTERS:
            imp = service.importer(key)
            if isinstance(imp, LoginImporter):
                login = imp.login_health()
                if login and login["connected_at"]:
                    login["signed_in_at"] = datetime.fromtimestamp(login["connected_at"], UTC).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
        runs = service.runs(key)
        streak = int(st.get("fail_streak") or 0)
        if status in ("off", "planned", "manual"):
            level = "off"
        elif status in ("error", "auth_error") or (login and login["state"] == "expired"):
            level = "err"
        elif status == "setup":
            level = "unset"  # never connected: not a problem, just unused
        elif login and login["state"] == "soon":
            level = "warn"
        elif status == "ok":
            level = "ok"
        else:
            level = "idle"  # connected but not synced yet, or syncing now
        return {
            "key": key,
            "status": status,
            "level": level,
            "last_ok_at": st.get("last_ok_at"),
            "last_error": st.get("last_error"),
            "last_error_at": st.get("last_error_at"),
            "streak": streak,
            "login": login,
            "runs": runs,
            "never_worked": not st.get("last_ok_at") and not st.get("last_sync_at"),
        }

    def health_summary(health: list[dict]) -> dict:
        counts = {"ok": 0, "err": 0, "warn": 0, "idle": 0, "unset": 0}
        for h in health:
            if h["level"] in counts:
                counts[h["level"]] += 1
        return counts

    @app.get("/api/sync-health")
    def sync_health_api():
        """The Sync page's health view as JSON, for a monitor on the home network."""
        out = {}
        for key in [*IMPORTERS, META_KEY]:
            h = health_view(key)
            if h["level"] in ("off", "unset"):
                continue
            out[key] = {
                "status": h["status"],
                "health": h["level"],
                "last_ok_at": h["last_ok_at"],
                "last_error": h["last_error"],
                "last_error_at": h["last_error_at"],
                "failures_in_a_row": h["streak"],
                "login": h["login"] and {"state": h["login"]["state"], "until": h["login"]["until"]},
            }
        return JSONResponse(out)

    @app.get("/sync", response_class=HTMLResponse)
    def sync_page(request: Request):
        cards = [integration_view(k) for k in SOURCE_ORDER]
        meta = integration_view(META_KEY)
        for c in [*cards, meta]:
            c["health"] = health_view(c["key"])
        return render(
            request,
            "sync.html",
            page="sync",
            cards=cards,
            summary=health_summary([c["health"] for c in [*cards, meta]]),
            meta=meta,
            manual_sources=[source_info(s) for s in MANUAL_SOURCES],
            schedule=schedule_text(),
            notify_on=service.notifier.configured,
        )

    @app.post("/sync/all")
    def sync_all():
        service.run_in_background(service.sync_all)
        return redirect("/sync", "Sync started for every configured integration.")

    @app.post("/sync/{key}")
    def sync_one(key: str, back: str = Form("/sync")):
        if key == META_KEY:
            if not settings.get("metadata_enabled"):
                return redirect(_safe_back(back), "Switch on metadata in Settings first.")
            service.run_in_background(service.fetch_metadata)
            return redirect(_safe_back(back), "Fetching covers and details in the background.")
        if key not in IMPORTERS:
            raise HTTPException(404, "Unknown integration")
        service.run_in_background(lambda: service.sync(key))
        return redirect(_safe_back(back), f"{source_info(key)['label']} sync started.")

    @app.post("/manual")
    def manual_add(
        title: str = Form(...), source: str = Form(...), status: str = Form("owned"), platform: str = Form("")
    ):
        if source not in MANUAL_SOURCES or status not in {"owned", "wishlist"}:
            raise HTTPException(400, "Unknown source")
        try:
            game_id = lib.add_manual(title[:200], source, status, platform.strip()[:60] or None)
        except ValueError:
            return redirect("/sync", "Enter a title first.", err=True)
        return redirect(f"/game/{game_id}", "Added to your library.")

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, i: str = ""):
        # No section chosen: a phone shows the list of sections; a wide screen
        # shows Appearance beside it.
        picked = i in SETTINGS_KEYS
        if not picked:
            i = "appearance"
        groups = [
            (label, [integration_view(k) for k in SOURCE_ORDER if source_info(k)["group"] == grp])
            for grp, label in GROUPS
        ]
        groups.append(("METADATA", [integration_view(META_KEY)]))
        return render(
            request,
            "settings.html",
            page="settings",
            groups=groups,
            section=i,
            picked=picked,
            sel=integration_view(i) if i in INTEGRATION_KEYS else None,
            can_store=cfg.can_store,
            general={
                "show_dlc": bool(settings.get("show_dlc")),
                "sync_hours": int(settings.get("sync_hours") or 0),
                "sync_time": str(settings.get("sync_time")),
                "sync_tz": str(settings.get("sync_tz") or ""),
                "zone": schedule_zone(settings).key,
                "server_zone": server_zone(),
                "zones": zone_groups(str(settings.get("sync_tz") or "")) if i == "general" else [],
                "next": schedule_text(),
                "scheduler": cfg.scheduler_enabled,
                "metadata_enabled": bool(settings.get("metadata_enabled")),
            },
            notify=notify_view() if i == "notifications" else None,
            art=art_view() if i == "art" else None,
            price=price_settings_view() if i == "prices" else None,
            linux=linux_settings_view() if i == "linux" else None,
            backup=backups.summary() if i == "backup" else None,
            collections=lib.collections() if i == "collections" else None,
            min_passphrase=MIN_PASSPHRASE,
            test_result=request.query_params.get("test", ""),
        )

    @app.post("/settings/integration/{key}")
    async def save_integration(key: str, request: Request):
        if key not in SOURCE_ORDER + [META_KEY]:
            raise HTTPException(404, "Unknown integration")
        form = await request.form()
        extras = extra_defaults(key)
        chosen = {name: bool(form.get(name)) for name in ("enabled", "wishlist", "dlc", *extras)}
        settings.set_integration(key, extras, **chosen)
        return redirect("/settings", "Saved.", i=key)

    def importer_or_404(key: str, kind: type):
        if key not in IMPORTERS or not issubclass(IMPORTERS[key], kind):
            raise HTTPException(404, "Unknown integration")
        return service.importer(key)

    def after_connect(key: str, msg: str) -> str:
        service.mark(key, "never", None)
        if settings.integration(key)["enabled"]:
            service.run_in_background(lambda: service.sync(key))
            msg += " First sync started; see the Sync page."
        return msg

    @app.post("/settings/connect/{key}")
    def connect(key: str, code: str = Form("")):
        imp = importer_or_404(key, LoginImporter)
        try:
            msg = imp.complete_login(code[:16384])
        except ImporterError as exc:
            log.warning("Connecting %s failed: %s", key, exc)
            return redirect("/settings", str(exc), err=True, i=key)
        return redirect("/settings", after_connect(key, msg), i=key)

    def device_importer(key: str):
        imp = importer_or_404(key, LoginImporter)
        if not getattr(imp, "supports_device_code", lambda: False)():
            raise HTTPException(404, "This integration has no sign-in code")
        return imp

    @app.post("/settings/device/{key}/start")
    def device_start(key: str):
        imp = device_importer(key)
        try:
            imp.device_start()
        except ImporterError as exc:
            log.warning("Getting a %s sign-in code failed: %s", key, exc)
            return redirect("/settings", str(exc), err=True, i=key)
        return redirect("/settings", i=key)

    @app.post("/settings/device/{key}/check")
    def device_check(key: str, request: Request):
        """Asks Microsoft once whether the code was used. The page calls it
        every few seconds (JSON); the Finish button posts it as a form."""
        imp = device_importer(key)
        wants_json = "application/json" in request.headers.get("accept", "")
        try:
            msg = imp.device_check()
        except ImporterError as exc:
            log.warning("Connecting %s with a sign-in code failed: %s", key, exc)
            if wants_json:
                return JSONResponse({"state": "error", "msg": str(exc)})
            return redirect("/settings", str(exc), err=True, i=key)
        if msg is None:
            if wants_json:
                return JSONResponse({"state": "waiting"})
            return redirect(
                "/settings",
                "Microsoft hasn't seen the sign-in yet. Enter the code on Microsoft's page and sign in, "
                "then come back; this page finishes by itself.",
                i=key,
            )
        msg = after_connect(key, msg)
        if wants_json:
            return JSONResponse({"state": "done", "msg": msg})
        return redirect("/settings", msg, i=key)

    @app.post("/settings/device/{key}/cancel")
    def device_cancel(key: str):
        device_importer(key).device_cancel()
        return redirect("/settings", "Sign-in code cancelled.", i=key)

    @app.post("/settings/disconnect/{key}")
    def disconnect(key: str, forget: str = Form("")):
        imp = importer_or_404(key, LoginImporter)
        imp.disconnect()
        service.mark(key, "never", None)
        msg = f"Disconnected from {imp.store_name}. The login was deleted from the server."
        if forget:
            res = lib.apply_import(key, [])
            msg += f" Removed {res.removed} imported games (games added by hand stay)."
        else:
            msg += " Games already imported stay in the library."
        return redirect("/settings", msg, i=key)

    @app.post("/settings/upload/{key}")
    async def upload_list(key: str, file: UploadFile = File(...)):
        imp = importer_or_404(key, FileImporter)
        data = await file.read(2 * 1024 * 1024 + 1)
        try:
            rows = parse_list(data, file.filename or "")
            imp.save(rows, file.filename or "")
        except ListError as exc:
            return redirect("/settings", f"List not imported: {exc}", err=True, i=key)
        except ImporterError as exc:
            return redirect("/settings", str(exc), err=True, i=key)
        if not settings.integration(key)["enabled"]:
            return redirect(
                "/settings",
                f"Saved a list of {len(rows)} games. Switch this integration on to import it.",
                i=key,
            )
        ok, msg = service.sync(key)
        return redirect("/settings", f"Uploaded {len(rows)} games. {msg}", err=not ok, i=key)

    @app.post("/settings/list/{key}/remove")
    def remove_list(key: str):
        imp = importer_or_404(key, FileImporter)
        imp.remove()
        res = lib.apply_import(key, [])
        service.mark(key, "never", None)
        return redirect(
            "/settings", f"List removed, with its {res.removed} games. Games added by hand stay.", i=key
        )

    @app.get("/settings/list-template.csv")
    def list_template():
        return PlainTextResponse(
            TEMPLATE_CSV,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="gamemanager-list-template.csv"'},
        )

    @app.post("/settings/connector/{key}")
    async def save_connector(request: Request, key: str):
        """Save the values typed into an integration's Connection form.

        A blank field keeps what is there; a ticked "Clear" box removes the value
        saved in Settings, so the env file's value (if any) is used again."""
        fields = FIELDS.get(key)
        if fields is None:
            raise HTTPException(404, "This integration has nothing to enter")
        if not cfg.can_store:
            return redirect(
                "/settings",
                "GameManager has no data folder to keep settings in. Check that the data volume is mounted at /data.",
                i=key,
            )
        form = await request.form()
        changes: dict[str, str | None] = {}
        for env, cred in fields.items():
            raw = form.get(env)
            value = raw.strip() if isinstance(raw, str) else ""
            if value:
                problem = check_value(cred, value)
                if problem:
                    return redirect("/settings", f"Not saved: {problem}", i=key)
                changes[env] = value
            elif form.get(f"clear_{env}"):
                changes[env] = None
        if not changes:
            msg = "Nothing changed. Type a new value, or tick Clear to remove one."
        else:
            cfg.save_values(changes)
            # New values: an old "rejected" verdict no longer applies until tested again.
            if service.state(key)["status"] == "auth_error":
                service.mark(key, "never", None)
            msg = "Saved."
        if form.get("action") == "test":
            if key == META_KEY:
                configured = service.igdb().is_configured()
            else:
                configured = service.importer(key).is_configured()
            if not configured:
                return redirect("/settings", f"{msg} Fill in the missing values to test.", i=key)
            ok, test_msg = service.test(key)
            return redirect("/settings", f"{msg} {test_msg}".strip(), i=key, test="ok" if ok else "err")
        return redirect("/settings", msg, i=key)

    @app.post("/settings/test/{key}")
    def test_integration(key: str):
        if key not in list(IMPORTERS) + [META_KEY]:
            raise HTTPException(404, "Unknown integration")
        ok, msg = service.test(key)
        return redirect("/settings", msg, i=key, test="ok" if ok else "err")

    def art_view() -> dict:
        count, size = service.art_store.usage()
        key = SGDB_CREDENTIALS[0]
        where = cfg.source(key.env)
        sgdb_state = service.state(SGDB_KEY)
        if not where:
            sgdb = ("off", "NOT SET")
        elif sgdb_state["status"] == "auth_error":
            sgdb = ("err", "REJECTED")
        elif sgdb_state["status"] == "ok":
            sgdb = ("ok", "SET · WORKS")
        else:
            sgdb = ("ok", "SET")
        return {
            "enabled": bool(settings.get("art_enabled")),
            "screenshots": bool(settings.get("art_screenshots")),
            "retro": bool(settings.get("art_retro")),
            "nintendo": bool(settings.get("art_nintendo")),
            "sgdb": bool(settings.get("art_sgdb")),
            "sgdb_key": {
                "label": key.label,
                "env": key.env,
                "hint": key.hint,
                "source": where,
                "cls": sgdb[0],
                "state": sgdb[1],
                "message": sgdb_state["message"] if sgdb_state["status"] in ("auth_error", "error") else "",
            },
            "pictures": count,
            "size_mb": round(size / 1_000_000, 1),
            "pending": service.art.pending(),
            "running": service.is_running(ART_KEY),
            "state": service.state(ART_KEY),
            "can_store": service.art_store.available,
            "can_save_keys": cfg.can_store,
        }

    @app.post("/settings/art")
    def save_art(
        enabled: str = Form(""),
        screenshots: str = Form(""),
        retro: str = Form(""),
        nintendo: str = Form(""),
        sgdb: str = Form(""),
    ):
        settings.set("art_enabled", bool(enabled))
        settings.set("art_screenshots", bool(screenshots))
        settings.set("art_retro", bool(retro))
        settings.set("art_nintendo", bool(nintendo))
        settings.set("art_sgdb", bool(sgdb))
        return redirect("/settings", "Saved.", i="art")

    @app.post("/settings/art/key")
    async def save_sgdb_key(request: Request):
        """The SteamGridDB key: saved like the other keys, never shown again."""
        if not cfg.can_store:
            return redirect("/settings", "GameManager has no data folder to keep settings in.", i="art")
        form = await request.form()
        cred = SGDB_CREDENTIALS[0]
        raw = form.get(cred.env)
        value = raw.strip() if isinstance(raw, str) else ""
        if value:
            problem = check_value(cred, value)
            if problem:
                return redirect("/settings", f"Not saved: {problem}", i="art")
            cfg.save_values({cred.env: value})
            service.mark(SGDB_KEY, "never", None)
            msg = "Saved."
        elif form.get("clear"):
            cfg.save_values({cred.env: None})
            service.mark(SGDB_KEY, "never", None)
            msg = "Cleared." if not cfg.has(cred.env) else "Cleared; the env file's key is used."
        else:
            msg = ""
        if form.get("action") == "test":
            if not cfg.has(cred.env):
                return redirect("/settings", f"{msg} Enter a key to test.".strip(), i="art")
            try:
                result = service.art.test_sgdb()
            except SteamGridDBError as exc:
                return redirect("/settings", f"{msg} {exc}".strip(), i="art", test="err")
            except Exception as exc:
                log.exception("Testing the SteamGridDB key failed")
                service.mark(SGDB_KEY, "error", unexpected(exc))
                return redirect("/settings", f"{msg} {unexpected(exc)}".strip(), i="art", test="err")
            return redirect("/settings", f"{msg} {result}".strip(), i="art", test="ok")
        return redirect("/settings", msg or "Nothing changed. Type a key, or tick Clear.", i="art")

    @app.post("/settings/art/{action}")
    def art_action(action: str):
        if action == "run":
            if not service.art.enabled:
                return redirect("/settings", "Pictures and details are switched off.", i="art")
            service.run_in_background(service.fetch_art)
            return redirect("/settings", "Fetching pictures and details in the background.", i="art")
        if action == "refresh":
            service.art.refresh()
            service.run_in_background(service.fetch_art)
            return redirect("/settings", "Looking at every game again in the background.", i="art")
        if action == "clear":
            service.art_store.clear()
            return redirect("/settings", "Pictures removed. They are fetched again on the next run.", i="art")
        raise HTTPException(404)

    def linux_settings_view() -> dict:
        counts = service.protondb.counts()
        return {
            "enabled": service.protondb.enabled,
            "days": service.protondb.days,
            "day_options": protondb.DAYS,
            "tiers": [
                (t, protondb.TIER_LABELS[t], protondb.TIER_HINTS[t], counts.get(t, 0))
                for t in (*protondb.TIERS, "pending")
            ],
            "unrated": counts.get("none", 0),
            "running": service.is_running(protondb.PROTONDB_KEY),
            "state": service.state(protondb.PROTONDB_KEY),
            "pending": len(service.protondb.due(lib.all_games())),
        }

    @app.post("/settings/linux")
    def save_linux(enabled: str = Form(""), days: int = Form(protondb.DEFAULT_DAYS)):
        was = service.protondb.enabled
        settings.set("protondb_enabled", bool(enabled))
        settings.set("protondb_days", days if days in protondb.DAYS else protondb.DEFAULT_DAYS)
        if enabled and not was:
            service.run_in_background(service.fetch_protondb)
            return redirect("/settings", "Saved. Looking up Linux ratings in the background.", i="linux")
        return redirect("/settings", "Saved.", i="linux")

    @app.post("/settings/linux/{action}")
    def linux_action(action: str):
        if action in ("run", "refresh"):
            if not service.protondb.enabled:
                return redirect("/settings", "Linux ratings are switched off.", i="linux")
            force = action == "refresh"
            service.run_in_background(lambda: service.fetch_protondb(force=force))
            msg = "Looking at every PC game again" if force else "Looking up Linux ratings"
            return redirect("/settings", f"{msg} in the background.", i="linux")
        if action == "clear":
            service.protondb.forget()
            return redirect(
                "/settings", "Linux ratings forgotten. They are looked up again on the next run.", i="linux"
            )
        raise HTTPException(404)

    def price_settings_view() -> dict:
        where = cfg.source(ITAD_KEY)
        st = service.state("itad")
        if not where:
            itad = ("off", "NOT SET")
        elif st["status"] == "auth_error":
            itad = ("err", "REJECTED")
        elif st["status"] == "ok":
            itad = ("ok", "SET · WORKS")
        else:
            itad = ("ok", "SET")
        kept = service.db.one("SELECT COUNT(*) AS n FROM price_cache")
        return {
            "regions": [(r.code, r.label) for r in REGIONS.values()],
            "region": prices.region.code,
            "hours": PRICE_HOURS,
            "hours_sel": int(prices.ttl // 3600),
            "stores": [(k, label, hint, prices.stores()[k]) for k, label, hint in PRICE_STORES],
            "itad_key": {
                "label": ITAD_CREDENTIAL.label,
                "env": ITAD_KEY,
                "hint": ITAD_CREDENTIAL.hint,
                "source": where,
                "cls": itad[0],
                "state": itad[1],
                "message": st["message"] if st["status"] in ("auth_error", "error") else "",
            },
            "kept": kept["n"] if kept else 0,
            "alerts": [
                {
                    "id": a["game_id"],
                    "title": a["title"],
                    "text": money(a["target"], a["currency"], prices.region.currency),
                    "best": best.get(a["game_id"], ""),
                }
                for a in service.price_alerts.all()
                for best in [prices.best_prices([a["game_id"]])]
            ],
            "running": service.is_running(PRICES_KEY),
            "state": service.state(PRICES_KEY),
            "can_save_keys": cfg.can_store,
        }

    @app.post("/settings/prices")
    async def save_prices(request: Request):
        form = await request.form()
        try:
            hours = int(str(form.get("hours") or 0))
        except ValueError:
            hours = 0
        prices.save_options(
            str(form.get("region") or ""),
            hours,
            {k: bool(form.get(f"store_{k}")) for k, _, _ in PRICE_STORES},
        )
        return redirect("/settings", "Saved. New look-ups use these settings.", i="prices")

    @app.post("/settings/prices/key")
    async def save_itad_key(request: Request):
        """The IsThereAnyDeal key: saved like the other keys, never shown again."""
        if not cfg.can_store:
            return redirect("/settings", "GameManager has no data folder to keep settings in.", i="prices")
        form = await request.form()
        raw = form.get(ITAD_KEY)
        value = raw.strip() if isinstance(raw, str) else ""
        if value:
            problem = check_value(ITAD_CREDENTIAL, value)
            if problem:
                return redirect("/settings", f"Not saved: {problem}", i="prices")
            cfg.save_values({ITAD_KEY: value})
            service.mark("itad", "never", None)
            msg = "Saved."
        elif form.get("clear"):
            cfg.save_values({ITAD_KEY: None})
            service.mark("itad", "never", None)
            msg = "Cleared." if not cfg.has(ITAD_KEY) else "Cleared; the env file's key is used."
        else:
            msg = ""
        if form.get("action") == "test":
            if not cfg.has(ITAD_KEY):
                return redirect("/settings", f"{msg} Enter a key to test.".strip(), i="prices")
            try:
                result = prices.test_itad()
            except SourceError as exc:
                service.mark("itad", "auth_error" if exc.auth else "error", str(exc))
                return redirect("/settings", f"{msg} {exc}".strip(), i="prices", test="err")
            except Exception as exc:
                log.exception("Testing the IsThereAnyDeal key failed")
                service.mark("itad", "error", unexpected(exc))
                return redirect("/settings", f"{msg} {unexpected(exc)}".strip(), i="prices", test="err")
            service.mark("itad", "ok", None)
            return redirect("/settings", f"{msg} {result}".strip(), i="prices", test="ok")
        return redirect("/settings", msg or "Nothing changed. Type a key, or tick Clear.", i="prices")

    @app.post("/settings/prices/clear")
    def clear_prices():
        n = prices.clear()
        return redirect(
            "/settings",
            f"Forgot {n} kept price look-ups. Prices are looked up again when asked for.",
            i="prices",
        )

    # ------------------------------------------------------------ backup
    def busy_keys() -> list[str]:
        return sorted(service._running)

    @app.post("/settings/backup/create")
    def backup_create(passphrase: str = Form(""), passphrase2: str = Form(""), pictures: str = Form("")):
        if passphrase != passphrase2:
            return redirect(
                "/settings", "Not made: the two passphrases are different.", i="backup", test="err"
            )
        try:
            path, name = backups.create(passphrase[:1024], pictures=bool(pictures))
        except BackupError as exc:
            return redirect("/settings", f"Not made: {exc}", i="backup", test="err")
        return FileResponse(
            path,
            media_type="application/zip",
            filename=name,
            headers={"Cache-Control": "no-store"},
            background=BackgroundTask(path.unlink, missing_ok=True),
        )

    @app.post("/settings/backup/restore")
    async def backup_restore(
        file: UploadFile = File(...), passphrase: str = Form(""), confirm: str = Form("")
    ):
        if not confirm:
            return redirect(
                "/settings",
                "Nothing was changed. Tick the box to say this server's library may be replaced.",
                i="backup",
                test="err",
            )
        if busy_keys():
            return redirect(
                "/settings",
                "Nothing was changed: a sync or picture run is going on. Try again when it has finished.",
                i="backup",
                test="err",
            )
        if not cfg.can_store:
            return redirect(
                "/settings", "GameManager has no data folder to restore into.", i="backup", test="err"
            )
        tmp = backups.upload_target()
        try:
            with open(tmp, "wb") as out:
                while chunk := await file.read(1024 * 1024):
                    out.write(chunk)
            contents = await run_in_threadpool(backups.restore, tmp, passphrase[:1024])
        except BackupError as exc:
            return redirect("/settings", str(exc), i="backup", test="err")
        finally:
            tmp.unlink(missing_ok=True)
        lib.forget_caches()
        msg = f"Restored the backup from {contents.created or 'an unknown date'}: {contents.games} games"
        if contents.lists:
            msg += f", {contents.lists} uploaded lists"
        if contents.secrets:
            msg += ", keys and logins"
        msg += (
            f" and {contents.pictures} pictures. A copy of the library as it was is kept in the data volume."
        )
        if contents.notes:
            msg += " " + " ".join(contents.notes)
        return redirect("/settings", msg, i="backup", test="ok")

    @app.post("/settings/general")
    def save_general(
        show_dlc: str = Form(""),
        sync_hours: int = Form(24),
        sync_time: str = Form(""),
        sync_tz: str = Form(""),
        metadata_enabled: str = Form(""),
        i: str = Form("general"),
    ):
        settings.set("show_dlc", bool(show_dlc))
        settings.set("sync_hours", sync_hours if sync_hours in (0, 1, 6, 24) else 24)
        msg = "Saved."
        if sync_time:
            if re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", sync_time):
                settings.set("sync_time", sync_time)
            else:
                msg = "Saved, but the sync time wasn't a time (like 03:00), so it was kept as it was."
        tz = sync_tz.strip()
        if not tz or valid_zone(tz):
            settings.set("sync_tz", tz)
        else:
            msg = "Saved, but that time zone isn't known (use a name like Europe/London), so it was kept as it was."
        settings.set("metadata_enabled", bool(metadata_enabled))
        return redirect("/settings", msg, i=i if i in SETTINGS_KEYS else "general")

    # ------------------------------------------------------- notifications
    def schedule_text() -> str:
        hours = int(settings.get("sync_hours") or 0)
        if hours <= 0:
            return "Automatic sync is off."
        if not cfg.scheduler_enabled:
            return "Automatic sync is switched off on the server (GM_SCHEDULER=off)."
        nxt = service.next_sync()
        if nxt is None:
            return ""
        tz = schedule_zone(settings)
        local = nxt.astimezone(tz)
        if nxt <= datetime.now(UTC) + timedelta(minutes=1):
            return "Next automatic sync: within a minute."
        return f"Next automatic sync: {local:%a %d %b %H:%M} ({tz.key})."

    def notify_view() -> dict:
        creds = []
        for c in NTFY_CREDENTIALS:
            where = cfg.source(c.env)
            creds.append(
                {
                    "label": c.label,
                    "env": c.env,
                    "hint": c.hint,
                    "kind": c.kind,
                    "optional": c.optional,
                    "source": where,
                    "state": "SET" if where else ("NOT SET" if c.optional else "MISSING"),
                    "cls": "ok" if where else ("off" if c.optional else "warn"),
                }
            )
        chosen = settings.get(NTFY_KINDS_SETTING) or {}
        n = service.notifier
        nxt = service.next_digest()
        tz = schedule_zone(settings)
        return {
            "digest": {
                "mode": n.digest_mode,
                "modes": DIGEST_MODES,
                "time": n.option(DIGEST_TIME_SETTING),
                "day": int(n.option(DIGEST_DAY_SETTING) or 0) % 7,
                "days": list(enumerate(WEEKDAYS)),
                "urgent": bool(n.option(URGENT_SETTING)),
                "held": n.queue.count() if n.queue else 0,
                "next": f"{nxt.astimezone(tz):%a %d %b %H:%M} ({tz.key})" if nxt else "",
            },
            "creds": creds,
            "configured": service.notifier.configured,
            "kinds": [(k, label, hint, bool(chosen.get(k, on))) for k, label, hint, on in NTFY_KINDS],
            "state": service.state(NOTIFY_KEY),
            "can_store": cfg.can_store,
        }

    @app.post("/settings/notifications")
    async def save_notifications(request: Request):
        form = await request.form()
        settings.set(NTFY_KINDS_SETTING, {k: bool(form.get(f"kind_{k}")) for k, _, _, _ in NTFY_KINDS})
        return redirect("/settings", "Saved.", i="notifications")

    @app.post("/settings/notifications/digest")
    async def save_digest(request: Request):
        """One message per event, or a daily or weekly digest."""
        form = await request.form()
        if form.get("action") == "send":
            if not service.notifier.configured:
                return redirect("/settings", "Set up the ntfy server first.", i="notifications")
            sent = service.send_digest()
            state = service.state(NOTIFY_KEY)
            if not sent:
                msg = state["message"] if state["status"] == "error" else "Nothing is waiting to be sent."
                return redirect("/settings", msg, i="notifications")
            return redirect(
                "/settings",
                f"Sent {sent} held alert{'s' if sent != 1 else ''} as one message.",
                i="notifications",
            )
        mode = str(form.get("mode") or "instant")
        if mode not in DIGEST_MODE_IDS:
            return redirect("/settings", "Choose how often to send.", i="notifications")
        at = str(form.get("time") or "18:00")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
            return redirect("/settings", "Not saved: the time must be like 18:00.", i="notifications")
        try:
            day = int(str(form.get("day") or "6"))
        except ValueError:
            day = 6
        before = service.notifier.digest_mode
        settings.set(DIGEST_SETTING, mode)
        settings.set(DIGEST_TIME_SETTING, at)
        settings.set(DIGEST_DAY_SETTING, day % 7)
        settings.set(URGENT_SETTING, bool(form.get("urgent")))
        if mode != before:
            # Digest: count from now. Straight away: send anything held at once.
            settings.set(LAST_DIGEST_SETTING, datetime.now(UTC).isoformat() if mode != "instant" else "")
        msg = {
            "instant": "Saved. Alerts go out as they happen.",
            "daily": f"Saved. One digest a day at {at}.",
            "weekly": f"Saved. One digest every {WEEKDAYS[day % 7]} at {at}.",
        }[mode]
        return redirect("/settings", msg, i="notifications")

    @app.post("/settings/notifications/server")
    async def save_ntfy(request: Request):
        """The ntfy server, topic and token: saved like the other keys, never shown again."""
        form = await request.form()
        changes: dict[str, str | None] = {}
        if cfg.can_store:
            for c in NTFY_CREDENTIALS:
                raw = form.get(c.env)
                value = raw.strip() if isinstance(raw, str) else ""
                if value:
                    problem = check_value(c, value)
                    if problem:
                        return redirect("/settings", f"Not saved: {problem}", i="notifications", test="err")
                    changes[c.env] = value
                elif form.get(f"clear_{c.env}"):
                    changes[c.env] = None
            if changes:
                cfg.save_values(changes)
        msg = "Saved." if changes else ""
        if form.get("action") == "test":
            if not service.notifier.configured:
                return redirect(
                    "/settings",
                    f"{msg} Enter the server address and topic to test.".strip(),
                    i="notifications",
                )
            try:
                service.notifier.send_now(
                    "GameManager test",
                    "Notifications from GameManager work. You'll hear about failed syncs, "
                    "logins that need signing in again and wishlist price drops.",
                    tags=["video_game"],
                    click=service.link("/settings?i=notifications"),
                )
            except NotifyError as exc:
                service.mark(NOTIFY_KEY, "error", str(exc))
                return redirect("/settings", f"{msg} {exc}".strip(), i="notifications", test="err")
            except Exception as exc:
                log.exception("Sending the test notification failed")
                service.mark(NOTIFY_KEY, "error", unexpected(exc))
                return redirect(
                    "/settings", f"{msg} {unexpected(exc)}".strip(), i="notifications", test="err"
                )
            service.mark(NOTIFY_KEY, "ok", "Test message sent.")
            return redirect(
                "/settings",
                f"{msg} Test message sent. Check the ntfy app.".strip(),
                i="notifications",
                test="ok",
            )
        if not cfg.can_store:
            return redirect(
                "/settings", "GameManager has no data folder to keep settings in.", i="notifications"
            )
        return redirect(
            "/settings", msg or "Nothing changed. Type a new value, or tick Clear.", i="notifications"
        )

    return app


def parse_amount(text: str) -> float | None:
    """A price typed by hand: 9.99, 9,99, £9.99 or 10. None if it isn't one."""
    t = re.sub(r"[^0-9.,]", "", text or "")
    if not t:
        return None
    if "," in t and "." not in t:
        t = t.replace(",", ".")
    t = t.replace(",", "")
    try:
        value = float(t)
    except ValueError:
        return None
    return value if 0 < value <= 100_000 else None


def when(value: str | None, tz) -> str:
    """A time GameManager stored (UTC, "YYYY-MM-DD HH:MM:SS") in the schedule's
    time zone, with how long ago: "Sat 19 Dec 20:05 (3 hours ago)"."""
    if not value:
        return ""
    try:
        at = datetime.fromisoformat(str(value).replace(" ", "T"))
    except ValueError:
        return str(value)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    secs = int((datetime.now(UTC) - at).total_seconds())
    if secs < 90:
        ago = "just now"
    elif secs < 5400:
        ago = f"{secs // 60} minutes ago"
    elif secs < 172800:
        ago = f"{round(secs / 3600)} hours ago"
    else:
        ago = f"{secs // 86400} days ago"
    return f"{at.astimezone(tz):%a %d %b %H:%M} ({ago})"


def until(value: float | None, tz) -> str:
    """A future (or just passed) time given in epoch seconds, in the schedule's
    time zone, with how long is left: "Mon 04 Jan 10:00 (in 15 days)"."""
    if not value:
        return ""
    at = datetime.fromtimestamp(float(value), UTC)
    secs = int((at - datetime.now(UTC)).total_seconds())
    if secs < 0:
        left = "passed"
    elif secs < 5400:
        left = f"in {max(1, secs // 60)} minutes"
    elif secs < 172800:
        left = f"in {round(secs / 3600)} hours"
    else:
        left = f"in {secs // 86400} days"
    return f"{at.astimezone(tz):%a %d %b %Y %H:%M} ({left})"


def _safe_back(back: str, fallback: str = "/sync") -> str:
    return back if back.startswith("/") and not back.startswith("//") and "\\" not in back else fallback
