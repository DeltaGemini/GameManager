"""Non-secret settings stored in the database (toggles, schedule)."""

from __future__ import annotations

import json
from typing import Any

from .db import Database

DEFAULTS: dict[str, Any] = {
    "show_dlc": True,
    "sync_hours": 6,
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
