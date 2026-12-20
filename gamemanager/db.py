"""SQLite storage. One file, kept in a Docker volume on the server."""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    strict_key TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'game',          -- 'game' or 'dlc'
    parent_id INTEGER REFERENCES games(id) ON DELETE SET NULL,
    year INTEGER,
    genre TEXT,
    developer TEXT,
    description TEXT,
    cover_url TEXT,
    system TEXT,                                -- console or retro system label
    igdb_id INTEGER,
    metadata_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS games_strict ON games(strict_key);
CREATE INDEX IF NOT EXISTS games_parent ON games(parent_id);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,                       -- 'owned' or 'wishlist'
    store_url TEXT,
    platform TEXT,
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (source, external_id)
);
CREATE INDEX IF NOT EXISTS entries_game ON entries(game_id);

CREATE TABLE IF NOT EXISTS known_dlc (
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'DLC',
    PRIMARY KEY (game_id, name)
);

-- DLC you said you own, where the store can't tell (Steam, Xbox, Nintendo).
-- key is the DLC's strict_key, so it survives metadata refreshes of known_dlc.
CREATE TABLE IF NOT EXISTS dlc_marks (
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    PRIMARY KEY (game_id, key)
);

CREATE TABLE IF NOT EXISTS dupe_decisions (
    a_id INTEGER NOT NULL,
    b_id INTEGER NOT NULL,
    decision TEXT NOT NULL,
    PRIMARY KEY (a_id, b_id)
);

-- Each merge from the Duplicates page, with what it needs to be undone:
-- snapshot is JSON holding the merged-away game's row and the rows it took
-- along (entries, lists, alerts, DLC marks, picture choices).
CREATE TABLE IF NOT EXISTS merge_log (
    id INTEGER PRIMARY KEY,
    keep_id INTEGER NOT NULL,
    drop_id INTEGER NOT NULL,
    keep_title TEXT NOT NULL,
    drop_title TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    merged_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Pictures downloaded into the data volume (<data dir>/media/<game id>/...).
CREATE TABLE IF NOT EXISTS art (
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                         -- cover, hero, logo, header, screenshot
    n INTEGER NOT NULL DEFAULT 0,               -- screenshots: 1..4
    source TEXT NOT NULL,                       -- steam, gog, epic, igdb...
    source_url TEXT NOT NULL,
    file TEXT NOT NULL,                         -- relative to <data dir>/media
    width INTEGER,
    height INTEGER,
    bytes INTEGER,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (game_id, kind, n)
);

-- Pictures picked by hand on a game's "Change pictures" page. source 'none'
-- means "no picture of this kind". Kept when pictures are removed and fetched
-- again, so a choice is never undone by the automatic run.
CREATE TABLE IF NOT EXISTS art_choices (
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                         -- cover, hero, logo, header, screenshot
    source TEXT NOT NULL,
    PRIMARY KEY (game_id, kind)
);

-- Store prices looked up on request, kept for a few hours so pages stay quick.
-- key is "q:<search words>" for a "Do I own it?" search or "g:<game id>" for a
-- library game; best_* is the cheapest price in the chosen country's currency.
CREATE TABLE IF NOT EXISTS price_cache (
    key TEXT NOT NULL,
    region TEXT NOT NULL,
    fetched_at REAL NOT NULL,                   -- Unix time
    payload TEXT NOT NULL,                      -- JSON, see prices/service.py
    best_amount REAL,
    best_currency TEXT,
    best_store TEXT,
    PRIMARY KEY (key, region)
);

-- "Tell me when it costs less than": one target price per wishlist game, in the
-- price country's currency. notified_price is the price last sent as an alert,
-- so a drop is told once, and again only if it gets cheaper still or after the
-- price went back above the target.
CREATE TABLE IF NOT EXISTS price_alerts (
    game_id INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    target REAL NOT NULL,
    currency TEXT NOT NULL,
    notified_price REAL,
    notified_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Your own lists ("Co-op", "Play next") and which games are on them.
CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS game_collections (
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    PRIMARY KEY (game_id, collection_id)
);
CREATE INDEX IF NOT EXISTS game_collections_col ON game_collections(collection_id);

-- Notifications held for the daily or weekly digest (notify.py).
CREATE TABLE IF NOT EXISTS notify_queue (
    id INTEGER PRIMARY KEY,
    kind TEXT,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- How well PC games run on Linux, from ProtonDB (protondb.py). appid is the Steam
-- app the game was looked up by (NULL: no Steam app found); tier NULL = no reports.
CREATE TABLE IF NOT EXISTS protondb (
    game_id INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    appid TEXT,
    tier TEXT,                                  -- platinum, gold, silver, bronze, borked, pending
    trending TEXT,
    best TEXT,
    confidence TEXT,
    total INTEGER NOT NULL DEFAULT 0,
    checked_at REAL NOT NULL                    -- Unix time
);

CREATE TABLE IF NOT EXISTS integration_state (
    source TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'never',       -- never, ok, error, auth_error
    message TEXT,
    last_sync_at TEXT,
    last_count INTEGER
);

-- One row per sync attempt of a store or IGDB, for the Sync page's health view.
-- Only the newest few per source are kept (see sync.RUNS_KEPT).
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,                   -- UTC
    seconds REAL,
    ok INTEGER NOT NULL,                        -- 1 worked, 0 failed
    auth INTEGER NOT NULL DEFAULT 0,            -- 1 = failed because the login or key was refused
    item_count INTEGER,
    message TEXT
);
CREATE INDEX IF NOT EXISTS sync_runs_source ON sync_runs(source, id);
"""


# Columns added after the first release, for databases made before them.
MIGRATIONS = {
    "integration_state": {
        "last_ok_at": "TEXT",  # UTC of the last sync that worked
        "last_error": "TEXT",  # the last failure's message, kept after a later success
        "last_error_at": "TEXT",  # UTC of that failure
        "fail_streak": "INTEGER",  # failed syncs in a row; 0 after one works
    },
    "entries": {
        "images": "TEXT",  # JSON {kind: url} the store gave for this entry
        "playtime_minutes": "INTEGER",  # time played, where the source reports it
        "last_played": "TEXT",  # UTC, where the source reports it
    },
    "games": {
        "igdb_images": "TEXT",  # JSON {kind: url} from IGDB, used where the stores have none
        "store_checked_at": "TEXT",  # when the store details were last fetched
        "art_checked_at": "TEXT",  # when pictures were last fetched; NULL = look again
        "sgdb_id": "INTEGER",  # the SteamGridDB game it matched
        "sgdb_images": "TEXT",  # JSON {kind: url} from SteamGridDB, the last resort
        "sgdb_checked_at": "TEXT",  # when SteamGridDB was last asked
        "play_status": "TEXT",  # backlog, playing, played, dropped; NULL = not set
        "release_date": "TEXT",  # "YYYY-MM-DD" from IGDB
        "genres": "TEXT",  # JSON list of genre names from IGDB
        "rating": "REAL",  # IGDB total rating, 0 to 100
        "rating_count": "INTEGER",
        "similar": "TEXT",  # JSON [[igdb id, name], ...] from IGDB
        "meta_version": "INTEGER",  # which IGDB fields were fetched (metadata.igdb.META_VERSION)
    },
}


class Database:
    """Thin wrapper around a SQLite file with a lock for the background syncer."""

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._lock = threading.RLock()
        self._conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        for table, columns in MIGRATIONS.items():
            have = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in columns.items():
                if name not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def close(self) -> None:
        self._conn.close()
