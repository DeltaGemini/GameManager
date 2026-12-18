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

CREATE TABLE IF NOT EXISTS dupe_decisions (
    a_id INTEGER NOT NULL,
    b_id INTEGER NOT NULL,
    decision TEXT NOT NULL,
    PRIMARY KEY (a_id, b_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS integration_state (
    source TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'never',       -- never, ok, error, auth_error
    message TEXT,
    last_sync_at TEXT,
    last_count INTEGER
);
"""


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
