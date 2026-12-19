"""The web UI: library, game page, 'Do I own it?', duplicates, sync and settings."""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__
from .art.store import KINDS as ART_KINDS
from .config import Config, load_config
from .db import Database
from .importers import IMPORTERS, PLANNED, SOURCE_ORDER, extra_defaults, source_info
from .importers.base import Credential, ImporterError
from .importers.files import TEMPLATE_CSV, FileImporter, ListError, parse_list
from .importers.login import LoginImporter
from .library import MANUAL_PREFIX, Game
from .metadata.igdb import CREDENTIALS as IGDB_CREDENTIALS
from .netguard import HomeNetworkMiddleware
from .sync import ART_KEY, META_KEY, SyncService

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
GROUP_ICONS = {"pc": "🖥️", "console": "🎮", "retro": "🕹️", "meta": "ℹ️"}
VIEWS = ("list", "covers")
# Settings sections that are not integrations.
PAGE_SECTIONS = ("appearance", "general", "art")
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


def create_app(config: Config | None = None, service: SyncService | None = None) -> FastAPI:
    cfg = config or load_config()
    if service is None:
        service = SyncService(cfg, Database(cfg.db_path))
    lib = service.library
    settings = service.settings
    FIELDS = connector_fields()
    INTEGRATION_KEYS = SOURCE_ORDER + [META_KEY]
    SETTINGS_KEYS = list(PAGE_SECTIONS) + INTEGRATION_KEYS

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
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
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
        attention = needs_attention()
        busy = any(service.is_running(k) for k in IMPORTERS)
        base = {
            "request": request,
            "nav": NAV,
            "dupe_count": len(lib.duplicate_pairs()),
            "header_state": "busy" if busy else ("warn" if attention else "ok"),
            "header_text": "Syncing…"
            if busy
            else (
                f"{attention} integration{'s' if attention != 1 else ''} need attention"
                if attention
                else "All integrations OK"
            ),
            "src": source_info,
            "group_icon": lambda grp: GROUP_ICONS.get(grp, "🎮"),
            "version": __version__,
        }
        base.update(ctx)
        return templates.TemplateResponse(request, name, base)

    def redirect(path: str, msg: str = "", **params) -> RedirectResponse:
        if msg:
            params["msg"] = msg
        qs = ("?" + urlencode(params)) if params else ""
        return RedirectResponse(path + qs, status_code=303)

    def kind_label(g: Game) -> str:
        return (g.system or ("PC" if "pc" in g.groups else "CONSOLE")).upper()

    def tile(g: Game, dlc_counts: dict[int, int], show_dlc: bool, href: str) -> dict:
        where = g.system or ("PC" if "pc" in g.groups else "Console")
        return {
            "game": g,
            "pal": g.id % 10,
            "kind_label": kind_label(g),
            "sub": " · ".join(x for x in (g.genre, where, g.developer) if x),
            "copies": len(g.owned_sources),
            "dlc": dlc_counts.get(g.id, 0) if show_dlc else 0,
            "href": href,
        }

    def detail_context(g: Game, back: Callable[[int], str]) -> dict:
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
            "dlc": lib.dlc_for(g.id) if show_dlc else [],
            "merged": sorted(titles) if len({t for t, _ in titles}) > 1 else [],
            "kind_label": kind_label(g),
        }

    # ------------------------------------------------------------ routes
    @app.get("/media/{game_id}/{kind}")
    def media(game_id: int, kind: str, n: int = 0, v: str = ""):
        """A picture kept in the data volume. With ?v= the address changes whenever
        the picture does, so browsers may keep it for a year."""
        if kind not in ART_KINDS or not 0 <= n <= 9:
            raise HTTPException(404)
        path = service.art_store.path(game_id, kind, n)
        if path is None or not path.is_file():
            raise HTTPException(404)
        cache = "public, max-age=31536000, immutable" if v else "public, max-age=86400"
        return FileResponse(path, media_type="image/webp", headers={"Cache-Control": cache})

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
    ) -> HTMLResponse:
        src = src or []
        view = view if view in VIEWS else "list"
        games = lib.all_games()
        shown = lib.search(games, q=q, own=own, group=group, sources=src, sort=sort)
        owned = [g for g in games if g.owned]
        show_dlc = bool(settings.get("show_dlc"))
        counts = lib.dlc_counts()
        present = [s for s in SOURCE_ORDER if any(s in g.sources for g in games)]

        def link(**change) -> str:
            params = {"q": q, "own": own, "group": group, "src": src, "sort": sort, "view": view}
            params.update(change)
            defaults = {"own": "owned", "group": "all", "sort": "title", "view": "list"}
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
        ctx = detail_context(selected, lambda pid: link(game=pid)) if selected else {"g": None}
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
            tiles=[tile(g, counts, show_dlc, link(game=g.id)) for g in shown],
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
            all_sources_href=link(src=[]),
            list_href=link(view="list", game=selected.id if selected else None),
            covers_href=link(view="covers", game=selected.id if selected else None),
            close_href=link(),
            has_filters=bool(q or src or group != "all" or own != "owned"),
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
    ):
        selected = lib.get(game) if game is not None else None
        if selected is not None and not selected.entries:
            selected = None
        return library_page(request, q, own, group, src, sort, view, selected)

    @app.get("/game/{game_id}", response_class=HTMLResponse)
    def game_page(request: Request, game_id: int):
        """A game's own address: the Library with that game chosen."""
        g = lib.get(game_id)
        if g is None or not g.entries:
            raise HTTPException(404, "Game not found")
        return library_page(request, selected=g)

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

        def names(sources: list[str]) -> list[str]:
            return [source_info(s)["label"] for s in sources]

        return {
            "query": q,
            "hits": [
                {
                    "id": g.id,
                    "title": g.title,
                    "owned": g.owned,
                    "sources": names(g.owned_sources if g.owned else g.sources),
                    "copies": len(g.owned_sources),
                }
                for g in hits
            ],
            "suggest": [{"id": g.id, "title": g.title} for g in suggest],
            "none": len((q or "").strip()) >= 2 and not hits,
        }

    @app.get("/check", response_class=HTMLResponse)
    def check_page(request: Request, q: str = ""):
        return render(request, "check.html", page="check", result=check_payload(q))

    @app.get("/api/check")
    def check_api(q: str = ""):
        return JSONResponse(check_payload(q))

    @app.get("/duplicates", response_class=HTMLResponse)
    def duplicates(request: Request):
        return render(request, "duplicates.html", page="dupes", pairs=lib.duplicate_pairs())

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
            "count": sum(1 for g in lib.all_games() if key in g.sources) if key != META_KEY else None,
            "phase": PLANNED[key].phase if key in PLANNED else None,
        }

    @app.get("/sync", response_class=HTMLResponse)
    def sync_page(request: Request):
        cards = [integration_view(k) for k in SOURCE_ORDER]
        return render(
            request,
            "sync.html",
            page="sync",
            cards=cards,
            meta=integration_view(META_KEY),
            manual_sources=[source_info(s) for s in MANUAL_SOURCES],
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
            return redirect("/sync", "Enter a title first.")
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
                "metadata_enabled": bool(settings.get("metadata_enabled")),
            },
            art=art_view() if i == "art" else None,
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

    @app.post("/settings/connect/{key}")
    def connect(key: str, code: str = Form("")):
        imp = importer_or_404(key, LoginImporter)
        try:
            msg = imp.complete_login(code[:4096])
        except ImporterError as exc:
            return redirect("/settings", str(exc), i=key)
        service.mark(key, "never", None)
        if settings.integration(key)["enabled"]:
            service.run_in_background(lambda: service.sync(key))
            msg += " First sync started; see the Sync page."
        return redirect("/settings", msg, i=key)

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
            return redirect("/settings", f"List not imported: {exc}", i=key)
        except ImporterError as exc:
            return redirect("/settings", str(exc), i=key)
        if not settings.integration(key)["enabled"]:
            return redirect(
                "/settings",
                f"Saved a list of {len(rows)} games. Switch this integration on to import it.",
                i=key,
            )
        ok, msg = service.sync(key)
        return redirect("/settings", f"Uploaded {len(rows)} games. {msg}", i=key)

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
        return {
            "enabled": bool(settings.get("art_enabled")),
            "screenshots": bool(settings.get("art_screenshots")),
            "pictures": count,
            "size_mb": round(size / 1_000_000, 1),
            "pending": service.art.pending(),
            "running": service.is_running(ART_KEY),
            "state": service.state(ART_KEY),
            "can_store": service.art_store.available,
        }

    @app.post("/settings/art")
    def save_art(enabled: str = Form(""), screenshots: str = Form("")):
        settings.set("art_enabled", bool(enabled))
        settings.set("art_screenshots", bool(screenshots))
        return redirect("/settings", "Saved.", i="art")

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

    @app.post("/settings/general")
    def save_general(
        show_dlc: str = Form(""),
        sync_hours: int = Form(6),
        metadata_enabled: str = Form(""),
        i: str = Form("general"),
    ):
        settings.set("show_dlc", bool(show_dlc))
        settings.set("sync_hours", sync_hours if sync_hours in (0, 1, 6, 24) else 6)
        settings.set("metadata_enabled", bool(metadata_enabled))
        return redirect("/settings", "Saved.", i=i if i in SETTINGS_KEYS else "general")

    return app


def _safe_back(back: str) -> str:
    return back if back.startswith("/") and not back.startswith("//") else "/sync"
