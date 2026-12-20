"""Non-secret settings stored in the database (toggles, schedule)."""

from __future__ import annotations

import json
import os
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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


def schedule_zone(settings: Settings) -> ZoneInfo:
    """The time zone the nightly sync time is in: the one chosen in Settings,
    else the container's TZ variable, else UTC."""
    for name in (str(settings.get("sync_tz") or ""), os.environ.get("TZ", "")):
        if valid_zone(name):
            return ZoneInfo(name)
    return ZoneInfo("UTC")
