"""Non-secret settings stored in the database (toggles, schedule)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from .db import Database

DEFAULTS: dict[str, Any] = {
    "show_dlc": True,
    "sync_hours": 24,  # 24 = every night at sync_time; 1 or 6 = every so many hours; 0 = off
    "sync_time": "03:00",  # in sync_tz
    "sync_tz": "",  # empty: the TZ environment variable, else UTC
    "metadata_enabled": False,
    # Pictures and details from the stores, kept in the data volume.
    "art_enabled": True,
    "art_screenshots": True,
    "art_retro": True,  # RetroManager's own pictures for retro games
    "art_nintendo": True,  # Nintendo's European store for Switch games
    "art_sgdb": True,  # SteamGridDB, only ever used once its key is entered
    # Store prices, looked up on request (see prices/)
    "price_region": "GB",
    "price_hours": 12,
    # Linux ratings from ProtonDB for PC games, refreshed after syncs (see protondb.py)
    "protondb_enabled": True,
    "protondb_days": 7,
}


class Settings:
    def __init__(self, db: Database):
        self.db = db

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.one("SELECT value FROM settings WHERE key = ?", (key,))
        if row is None:
            return DEFAULTS.get(key, default)
        return json.loads(row["value"])

    def set(self, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    # Per-integration options -------------------------------------------------
    def integration(self, source: str, extras: dict[str, bool] | None = None) -> dict[str, bool]:
        """The options for one integration. ``extras`` names an importer's own
        choices with their defaults; they are returned alongside the usual ones."""
        stored = self.get(f"integration.{source}", {}) or {}
        out = {
            "enabled": bool(stored.get("enabled", True)),
            "wishlist": bool(stored.get("wishlist", True)),
            "dlc": bool(stored.get("dlc", True)),
        }
        for name, default in (extras or {}).items():
            out[name] = bool(stored.get(name, default))
        return out

    def set_integration(self, source: str, extras: dict[str, bool] | None = None, **opts: bool) -> None:
        cur = self.integration(source, extras)
        cur.update({k: bool(v) for k, v in opts.items() if k in cur})
        self.set(f"integration.{source}", cur)


def valid_zone(name: str) -> bool:
    if not name or len(name) > 64 or name.startswith("/") or ".." in name:
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


_REGIONS = (
    "Africa",
    "America",
    "Antarctica",
    "Arctic",
    "Asia",
    "Atlantic",
    "Australia",
    "Europe",
    "Indian",
    "Pacific",
)


def _offset(zone: ZoneInfo, now: datetime) -> str:
    off = now.astimezone(zone).utcoffset() or timedelta(0)
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    h, m = divmod(abs(mins), 60)
    return f"UTC{sign}{h:02d}:{m:02d}"


def zone_groups(current: str = "", now: datetime | None = None) -> list[tuple[str, list[tuple[str, str]]]]:
    """IANA zones for the Settings picker, grouped by region, each labelled
    with its city and current UTC offset (e.g. "London (UTC+00:00)"). Legacy
    aliases such as "GB" are left out unless one is the saved value."""
    now = now or datetime.now(UTC)
    groups: dict[str, list[tuple[str, str]]] = {r: [] for r in _REGIONS}
    for name in available_timezones():
        region, _, rest = name.partition("/")
        if region not in groups or not rest:
            continue
        place = rest.replace("_", " ").replace("/", " / ")
        groups[region].append((name, f"{place} ({_offset(ZoneInfo(name), now)})"))
    out = [("Common", [("UTC", "UTC (UTC+00:00)")])]
    known = {"UTC"}
    for region in _REGIONS:
        items = sorted(groups[region], key=lambda z: z[1].casefold())
        known.update(k for k, _ in items)
        out.append((region, items))
    if current and current not in known and valid_zone(current):
        out[0][1].append((current, f"{current} ({_offset(ZoneInfo(current), now)})"))
    return out


def server_zone() -> str:
    """The zone used when none is chosen in Settings: the container's TZ, else UTC."""
    name = os.environ.get("TZ", "")
    return name if valid_zone(name) else "UTC"


def schedule_zone(settings: Settings) -> ZoneInfo:
    """The time zone the nightly sync time is in: the one chosen in Settings,
    else the container's TZ variable, else UTC."""
    for name in (str(settings.get("sync_tz") or ""), os.environ.get("TZ", "")):
        if valid_zone(name):
            return ZoneInfo(name)
    return ZoneInfo("UTC")
