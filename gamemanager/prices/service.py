"""Price look-ups: asked for on request, run against every store at once, kept
in SQLite for a few hours so the same search or game page is instant next time.

Nothing is fetched while a page is drawn. Pages only read what is already kept
(``cached`` and ``best_prices``); the stores are asked when someone presses
"Check prices" (or types into "Do I own it?" and nothing in the library matches),
and by "Check all wishlist prices" in the background.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import httpx

from ..config import Config
from ..db import Database
from ..library import Game
from ..matching import loose_key, similarity, strict_key, title_numbers, title_score
from ..settings_store import Settings
from . import sources
from .regions import REGIONS, Region, money, region

log = logging.getLogger("gamemanager.prices")

PRICES_KEY = "prices"  # integration_state row for the wishlist run
# (key, label, what it is) in the order shown in Settings
STORES = [
    ("steam", "Steam", "Steam's own store prices. No key."),
    ("gog", "GOG", "GOG's own store prices. No key; unofficial."),
    (
        "nintendo",
        "Nintendo eShop",
        "Switch prices from Nintendo's European store. UK and some EU countries only.",
    ),
    (
        "xbox",
        "Xbox Store",
        "Microsoft's store catalogue (Xbox and PC Game Pass-free prices). No key; unofficial.",
    ),
    (
        "cheapshark",
        "CheapShark",
        "Free comparison site: Epic, Humble, Fanatical, Green Man Gaming and more, plus the lowest "
        "price ever. US dollars only. Not used when IsThereAnyDeal has a key.",
    ),
    (
        "psn",
        "PlayStation Store link",
        "No public prices, so results link to the PlayStation Store's own search.",
    ),
    (
        "epic",
        "Epic Games Store link",
        "Epic's prices come through CheapShark or IsThereAnyDeal; this adds a link to Epic's own search.",
    ),
    (
        "itad",
        "IsThereAnyDeal",
        "Comparison site with prices in your own currency for about 30 PC stores and the lowest "
        "price ever. Needs a free API key, entered below.",
    ),
]
HOURS = (6, 12, 24, 72)
DEFAULT_HOURS = 12
MAX_GAMES = 4  # titles shown for one search
MIN_SCORE = 0.5
WISHLIST_PAUSE = 1.5
EXTRA_WORDS = (
    "soundtrack",
    "ost",
    "artbook",
)  # seconds between games in the wishlist run, to go easy on the stores


def rank(query: str, title: str) -> float:
    """How likely a store's title is the game someone typed, 0 to 1. Unlike
    title_score a sequel still counts ("hades" finds Hades II too), just lower."""
    lq, lt = loose_key(query) or strict_key(query), loose_key(title) or strict_key(title)
    if not lq or not lt:
        return 0.0
    if lq == lt:
        return 1.0
    if title_numbers(query) and title_numbers(query) != title_numbers(title):
        return 0.3 * similarity(query, title)
    words = [w for w in lq.split() if not w.isdigit()]
    if words and not any(w in lt.split() for w in words):
        return 0.4 * similarity(query, title)  # shares no word with what was typed
    if lt.startswith(lq + " ") or lt.startswith(lq + ":"):
        return 0.85
    if all(w in lt.split() for w in lq.split()):
        return 0.7
    return similarity(query, title)


class PriceService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        config: Config,
        client_factory: Callable[[], httpx.Client],
    ):
        self.db = db
        self.settings = settings
        self.config = config
        self._client_factory = client_factory
        self.clock: Callable[[], float] = time.time
        self.sleep: Callable[[float], None] = time.sleep
        self.should_stop: Callable[[], bool] = lambda: False
        # Called with (game, payload) after every fresh look-up of a library game (price alerts).
        self.on_game_price: Callable[[Game, dict], None] | None = None

    # ------------------------------------------------------------ options
    @property
    def region(self) -> Region:
        return region(self.settings.get("price_region"))

    @property
    def ttl(self) -> float:
        hours = self.settings.get("price_hours")
        return float(hours if hours in HOURS else DEFAULT_HOURS) * 3600

    def stores(self) -> dict[str, bool]:
        stored = self.settings.get("price_stores") or {}
        return {k: bool(stored.get(k, True)) for k, _, _ in STORES}

    def save_options(self, region_code: str, hours: int, stores: dict[str, bool]) -> None:
        self.settings.set("price_region", region_code if region_code in REGIONS else self.region.code)
        self.settings.set("price_hours", hours if hours in HOURS else DEFAULT_HOURS)
        self.settings.set("price_stores", {k: bool(stores.get(k)) for k, _, _ in STORES})

    @property
    def itad_key(self) -> str:
        return self.config.secret(sources.ITAD_KEY)

    def test_itad(self) -> str:
        with self._client_factory() as client:
            return sources.itad_test(client, self.itad_key)

    # -------------------------------------------------------------- cache
    def _row(self, key: str):
        return self.db.one(
            "SELECT fetched_at, payload FROM price_cache WHERE key = ? AND region = ?",
            (key, self.region.code),
        )

    def cached(self, key: str) -> dict | None:
        """What is kept for a key, fresh or not ("stale" says which). Never asks a store."""
        row = self._row(key)
        if row is None:
            return None
        try:
            payload = json.loads(row["payload"])
        except ValueError:
            return None
        payload["stale"] = self.clock() - row["fetched_at"] > self.ttl
        return payload

    def _keep(self, key: str, payload: dict) -> None:
        best = payload.get("best") or {}
        self.db.execute(
            "INSERT INTO price_cache(key, region, fetched_at, payload, best_amount, best_currency, best_store) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key, region) DO UPDATE SET "
            "fetched_at = excluded.fetched_at, payload = excluded.payload, best_amount = excluded.best_amount, "
            "best_currency = excluded.best_currency, best_store = excluded.best_store",
            (
                key,
                self.region.code,
                payload["fetched_ts"],
                json.dumps(payload),
                best.get("price"),
                best.get("currency"),
                best.get("store_label"),
            ),
        )

    def clear(self) -> int:
        return self.db.execute("DELETE FROM price_cache").rowcount

    def best_prices(self, game_ids: list[int]) -> dict[int, str]:
        """The cheapest kept price of each library game, as text ("£5.24 on Steam"). One query."""
        if not game_ids:
            return {}
        keys = [f"g:{i}" for i in game_ids]
        out: dict[int, str] = {}
        for chunk in range(0, len(keys), 500):
            part = keys[chunk : chunk + 500]
            rows = self.db.query(
                f"SELECT key, best_amount, best_currency, best_store FROM price_cache "  # noqa: S608 - placeholders only
                f"WHERE region = ? AND best_amount IS NOT NULL AND key IN ({','.join('?' * len(part))})",
                (self.region.code, *part),
            )
            for r in rows:
                text = money(r["best_amount"], r["best_currency"], self.region.currency)
                out[int(r["key"][2:])] = f"{text} on {r['best_store']}" if r["best_amount"] else text
        return out

    # ------------------------------------------------------------- lookups
    def lookup(self, query: str, force: bool = False) -> dict:
        """Prices for whatever someone typed into "Do I own it?"."""
        query = " ".join(query.split())[:120]
        key = "q:" + (loose_key(query) or strict_key(query))
        if not force:
            kept = self.cached(key)
            if kept and not kept["stale"]:
                return kept
        payload = self._ask(query, lambda title: rank(query, title) >= MIN_SCORE)
        payload["games"] = self._group(query, payload.pop("_offers"), payload.pop("_lows"))
        self._finish(payload)
        self._keep(key, payload)
        payload["stale"] = False
        return payload

    def lookup_game(self, game: Game, force: bool = False) -> dict:
        """Prices for one library game (a wishlist game, usually). Uses the
        game's own Steam app id when it has one, so the Steam price is exact."""
        key = f"g:{game.id}"
        if not force:
            kept = self.cached(key)
            if kept and not kept["stale"] and kept.get("query") == game.title:
                return kept
        appid = next(
            (
                e["external_id"]
                for e in game.entries
                if e["source"] == "steam" and str(e["external_id"]).isdigit()
            ),
            None,
        )
        payload = self._ask(game.title, lambda t: title_score(t, game.title) >= 0.8, steam_appid=appid)
        offers = [
            o
            for o in payload.pop("_offers")
            if (appid and o.store == "steam" and not o.via) or title_score(o.title, game.title) >= 0.8
        ]
        lows = [lo for lo in payload.pop("_lows") if title_score(lo.title, game.title) >= 0.8]
        payload["games"] = [self._game_block(game.title, offers, lows)] if offers or lows else []
        self._finish(payload)
        self._keep(key, payload)
        payload["stale"] = False
        if self.on_game_price is not None:
            try:
                self.on_game_price(game, payload)
            except Exception:  # an alert must never break a price look-up
                log.exception("Checking the price alert failed")
        return payload

    def _ask(self, query: str, wanted: Callable[[str], bool], steam_appid: str | None = None) -> dict:
        reg = self.region
        on = self.stores()
        itad_key = self.itad_key if on["itad"] else ""
        jobs: dict[str, Callable[[httpx.Client], sources.Found]] = {}
        if on["steam"]:
            if steam_appid:
                jobs["Steam"] = lambda c: sources.steam_app(c, steam_appid, query, reg)
            else:
                jobs["Steam"] = lambda c: sources.steam_search(c, query, reg)
        if on["gog"]:
            jobs["GOG"] = lambda c: sources.gog_search(c, query, reg)
        if on["nintendo"] and reg.nintendo:
            jobs["Nintendo eShop"] = lambda c: sources.nintendo_search(c, query, reg)
        if on["xbox"]:
            jobs["Xbox Store"] = lambda c: sources.xbox_search(c, query, reg)
        if itad_key:
            jobs["IsThereAnyDeal"] = lambda c: sources.itad_search(c, query, reg, itad_key, wanted)
        elif on["cheapshark"]:
            jobs["CheapShark"] = lambda c: sources.cheapshark_search(c, query, wanted)

        offers: list[sources.Offer] = []
        lows: list[sources.Low] = []
        errors: list[dict] = []
        if jobs:
            with self._client_factory() as client, ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                futures = {name: pool.submit(job, client) for name, job in jobs.items()}
                for name, fut in futures.items():
                    try:
                        found = fut.result()
                    except sources.SourceError as exc:
                        errors.append({"store": name, "message": str(exc)})
                        continue
                    except Exception as exc:  # a store's answer we didn't expect: skip that store only
                        log.warning("Price look-up at %s failed: %s", name, type(exc).__name__)
                        errors.append(
                            {
                                "store": name,
                                "message": f"{name} sent an answer GameManager didn't understand.",
                            }
                        )
                        continue
                    offers.extend(found.offers)
                    lows.extend(found.lows)
        now = self.clock()
        return {
            "query": query,
            "region": reg.code,
            "currency": reg.currency,
            "fetched_ts": now,
            "fetched_at": datetime.fromtimestamp(now, tz=UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "errors": errors,
            "links": [link for link in sources.search_links(query, reg) if on.get(link["key"], True)],
            "_offers": offers,
            "_lows": lows,
        }

    def _group(self, query: str, offers: list[sources.Offer], lows: list[sources.Low]) -> list[dict]:
        groups: dict[str, list[sources.Offer]] = {}
        extras = not any(w in strict_key(query).split() for w in EXTRA_WORDS)
        for o in offers:
            if extras and any(w in strict_key(o.title).split() for w in EXTRA_WORDS):
                continue  # soundtracks and art books, unless that is what was asked for
            if rank(query, o.title) >= MIN_SCORE:
                groups.setdefault(loose_key(o.title) or strict_key(o.title), []).append(o)
        ranked = sorted(
            groups.items(),
            key=lambda kv: (
                -max(rank(query, o.title) for o in kv[1]),
                -len({o.store for o in kv[1]}),
                kv[0],
            ),
        )
        # A title no store has a price for (a free tool, a delisted extra) is only
        # shown when it is exactly what was typed.
        ranked = [
            (k, items)
            for k, items in ranked
            if any(o.price is not None for o in items) or max(rank(query, o.title) for o in items) == 1.0
        ]
        out = []
        for gkey, items in ranked[:MAX_GAMES]:
            title = next((o.title for o in items if o.store == "steam"), items[0].title)
            mine = [lo for lo in lows if (loose_key(lo.title) or strict_key(lo.title)) == gkey]
            out.append(self._game_block(title, items, mine))
        return out

    def _game_block(self, title: str, offers: list[sources.Offer], lows: list[sources.Low]) -> dict:
        home = self.region.currency
        direct = {o.store for o in offers if not o.via}
        best_per_store: dict[str, sources.Offer] = {}
        for o in offers:
            if o.via and o.store in direct:
                continue  # the store itself was asked, in the home currency
            cur = best_per_store.get(o.store)
            if cur is None or _price_key(o) < _price_key(cur):
                best_per_store[o.store] = o
        kept = sorted(best_per_store.values(), key=_price_key)
        local = [o.to_dict() for o in kept if o.currency == home]
        other = [o.to_dict() for o in kept if o.currency != home]
        for o in local + other:
            o["price_text"] = (
                money(o["price"], o["currency"], home) if o["price"] is not None else "No price shown"
            )
            o["regular_text"] = money(o["regular"], o["currency"], home) if o["cut"] else ""
        priced = [o for o in local if o["price"] is not None]
        low = min(lows, key=lambda lo: (lo.currency != home, lo.price), default=None)
        return {
            "title": title,
            "key": loose_key(title) or strict_key(title),
            "platforms": sorted({o["platform"] for o in local + other}),
            "offers": local,
            "other": other,
            "best": priced[0] if priced else None,
            "low": {
                "text": money(low.price, low.currency, home),
                "via": low.via,
                "when": low.when,
                "currency": low.currency,
            }
            if low
            else None,
        }

    def _finish(self, payload: dict) -> None:
        bests = [g["best"] for g in payload["games"] if g.get("best")]
        payload["best"] = min(bests, key=lambda b: b["price"]) if bests else None

    # --------------------------------------------------------- wishlist run
    def refresh_wishlist(self, games: list[Game], force: bool = False) -> int:
        """Look up every wishlist game whose kept prices are out of date. Returns how many were asked."""
        asked = 0
        for g in games:
            if self.should_stop():
                break
            kept = self.cached(f"g:{g.id}")
            if not force and kept and not kept["stale"] and kept.get("query") == g.title:
                continue
            try:
                self.lookup_game(g, force=True)
            except Exception:  # one game's trouble must not stop the run
                log.warning("Price look-up for a wishlist game failed", exc_info=False)
            asked += 1
            self.sleep(WISHLIST_PAUSE)
        return asked


def _price_key(o: Any) -> tuple:
    return (o.price is None, o.price if o.price is not None else 0.0, o.store_label)
