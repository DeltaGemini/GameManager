"""How well PC games run on Linux, from ProtonDB's community reports.

ProtonDB rates Steam games by how they run through Proton (Valve's Windows
layer for Linux): Platinum, Gold, Silver, Bronze or Borked. Ratings are looked
up by Steam app id. Games from other PC stores (GOG, Epic...) are matched to a
Steam app by their exact title first.

Nothing is fetched while a page is drawn. The look-ups run in the background
after each sync (and from Settings), and are kept in the ``protondb`` table:
a game is asked about again only once its rating is older than the chosen
number of days. ProtonDB's summary address is public but unofficial.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx

from .db import Database
from .matching import loose_key, strict_key
from .settings_store import Settings

if TYPE_CHECKING:
    from .library import Game

log = logging.getLogger("gamemanager.protondb")

PROTONDB_KEY = "protondb"  # integration_state row for the background run
SUMMARY_URL = "https://www.protondb.com/api/v1/reports/summaries/{appid}.json"
APP_URL = "https://www.protondb.com/app/{appid}"
STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"

# Best first. "pending" means too few reports for a rating yet.
TIERS = ("platinum", "gold", "silver", "bronze", "borked")
TIER_LABELS = {
    "platinum": "Platinum",
    "gold": "Gold",
    "silver": "Silver",
    "bronze": "Bronze",
    "borked": "Borked",
    "pending": "Pending",
}
TIER_HINTS = {
    "platinum": "Runs perfectly out of the box",
    "gold": "Runs perfectly after tweaks",
    "silver": "Runs with minor issues, but generally playable",
    "bronze": "Runs, but often crashes or has issues that make it hard to play",
    "borked": "Won't start or is unplayable",
    "pending": "Not enough reports for a rating yet",
}
# Library filter: (value, label). A tier keeps that tier and better.
FILTERS = [
    ("platinum", "Platinum"),
    ("gold", "Gold or better"),
    ("silver", "Silver or better"),
    ("bronze", "Bronze or better"),
    ("borked", "Borked"),
    ("unrated", "No rating yet"),
]
FILTER_KEYS = {k for k, _ in FILTERS}
DAYS = (3, 7, 14, 30)
DEFAULT_DAYS = 7
NO_MATCH_DAYS = 30  # a non-Steam game with no Steam app is searched again after this
PAUSE = 0.3  # seconds between look-ups, to go easy on ProtonDB and Steam
MAX_ERRORS = 5  # look-ups failing in a row before the run gives up


class ProtonDBError(Exception):
    """The run gave up: ProtonDB or Steam kept failing. The message is safe to show."""


@dataclass
class Rating:
    appid: str | None
    tier: str | None  # platinum ... borked, pending; None = no reports
    trending: str | None = None
    best: str | None = None
    confidence: str | None = None
    total: int = 0
    checked_at: float = 0.0

    @property
    def rated(self) -> bool:
        return self.tier in TIERS

    @property
    def label(self) -> str:
        return TIER_LABELS.get(self.tier or "", "No reports")

    @property
    def hint(self) -> str:
        return TIER_HINTS.get(self.tier or "", "Nobody has reported on this game yet")

    @property
    def url(self) -> str | None:
        return APP_URL.format(appid=self.appid) if self.appid else None

    @property
    def trending_label(self) -> str:
        return TIER_LABELS.get(self.trending or "", "")


def _tier(value) -> str | None:
    value = str(value or "").strip().lower()
    return value if value in TIER_LABELS else None


def load(db: Database, game_id: int | None = None) -> dict[int, Rating]:
    """Kept ratings by game id (one game's, if given)."""
    sql = "SELECT * FROM protondb" + (" WHERE game_id = ?" if game_id is not None else "")
    return {
        r["game_id"]: Rating(
            appid=r["appid"],
            tier=r["tier"],
            trending=r["trending"],
            best=r["best"],
            confidence=r["confidence"],
            total=r["total"] or 0,
            checked_at=r["checked_at"],
        )
        for r in db.query(sql, (game_id,) if game_id is not None else ())
    }


def passes(g: Game, want: str) -> bool:
    """The Library's Linux filter. Only PC games ever pass."""
    if "pc" not in g.groups:
        return False
    r = g.proton
    if want == "unrated":
        return r is None or not r.rated
    if r is None or not r.rated:
        return False
    if want == "borked":
        return r.tier == "borked"
    return want in TIERS and TIERS.index(r.tier) <= TIERS.index(want)


def steam_appid(g: Game) -> str | None:
    for e in g.entries:
        ext = str(e["external_id"])
        if e["source"] == "steam" and ext.isdigit():  # games added by hand have "manual:" ids
            return ext
    return None


class ProtonDBService:
    def __init__(self, db: Database, settings: Settings, client_factory: Callable[[], httpx.Client]):
        self.db = db
        self.settings = settings
        self._client_factory = client_factory
        self.clock: Callable[[], float] = time.time
        self.sleep: Callable[[float], None] = time.sleep
        self.should_stop: Callable[[], bool] = lambda: False

    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("protondb_enabled"))

    @property
    def days(self) -> int:
        d = self.settings.get("protondb_days")
        return d if d in DAYS else DEFAULT_DAYS

    # ------------------------------------------------------------ what to ask
    def due(self, games: list[Game], force: bool = False) -> list[Game]:
        """PC games with no rating kept, or one older than the chosen days."""
        kept = load(self.db)
        now = self.clock()
        out = []
        for g in games:
            if g.kind != "game" or "pc" not in g.groups:
                continue
            r = kept.get(g.id)
            sid = steam_appid(g)
            if force or r is None or (sid and r.appid != sid):  # new, or a Steam copy turned up
                out.append(g)
            elif now - r.checked_at >= (self.days if r.appid else NO_MATCH_DAYS) * 86400:
                out.append(g)
        return out

    def counts(self) -> dict[str, int]:
        rows = self.db.query("SELECT tier, COUNT(*) AS n FROM protondb GROUP BY tier")
        return {(r["tier"] or "none"): r["n"] for r in rows}

    # --------------------------------------------------------------- look-ups
    def find_appid(self, client: httpx.Client, g: Game) -> str | None:
        """The Steam app with exactly this game's title, for games not bought on Steam."""
        want = {strict_key(g.title), loose_key(g.title)} - {""}
        if not want:
            return None
        region = str(self.settings.get("price_region") or "GB")
        resp = client.get(STEAM_SEARCH, params={"term": g.title, "cc": region, "l": "english"})
        resp.raise_for_status()
        for item in (resp.json() or {}).get("items") or []:
            if not isinstance(item, dict) or item.get("type") != "app" or not item.get("id"):
                continue
            name = str(item.get("name") or "")
            if strict_key(name) in want or (loose_key(name) and loose_key(name) in want):
                return str(item["id"])
        return None

    def summary(self, client: httpx.Client, appid: str) -> dict | None:
        """ProtonDB's summary for a Steam app, or None when it has no reports."""
        resp = client.get(SUMMARY_URL.format(appid=appid), headers={"Accept": "application/json"})
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        body = resp.json()
        return body if isinstance(body, dict) else None

    def save(self, game_id: int, appid: str | None, body: dict | None) -> None:
        body = body or {}
        total = body.get("total")
        self.db.execute(
            "INSERT INTO protondb(game_id, appid, tier, trending, best, confidence, total, checked_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(game_id) DO UPDATE SET appid = excluded.appid, "
            "tier = excluded.tier, trending = excluded.trending, best = excluded.best, "
            "confidence = excluded.confidence, total = excluded.total, checked_at = excluded.checked_at",
            (
                game_id,
                appid,
                _tier(body.get("tier")),
                _tier(body.get("trendingTier")),
                _tier(body.get("bestReportedTier")),
                str(body["confidence"])[:20] if body.get("confidence") else None,
                int(total) if isinstance(total, int | float) else 0,
                self.clock(),
            ),
        )

    def refresh(self, games: list[Game], force: bool = False) -> tuple[int, int]:
        """Look up every game that is due. Returns (looked up, failed)."""
        todo = self.due(games, force)
        if not todo:
            return 0, 0
        done = failed = in_a_row = 0
        with self._client_factory() as client:
            for g in todo:
                if self.should_stop():
                    break
                try:
                    appid = steam_appid(g) or self.find_appid(client, g)
                    body = self.summary(client, appid) if appid else None
                except (httpx.HTTPError, ValueError) as exc:
                    failed += 1
                    in_a_row += 1
                    log.warning("ProtonDB look-up for game %s failed: %s", g.id, type(exc).__name__)
                    if in_a_row >= MAX_ERRORS:
                        raise ProtonDBError(
                            f"{in_a_row} look-ups failed in a row ({type(exc).__name__})."
                        ) from exc
                    continue
                in_a_row = 0
                self.save(g.id, appid, body)
                done += 1
                self.sleep(PAUSE)
        return done, failed

    def forget(self) -> None:
        self.db.execute("DELETE FROM protondb")
