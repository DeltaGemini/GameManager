"""Library queries and the rules for applying an import to the database."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from functools import cached_property

from . import protondb
from .art.store import Picture, load_pictures
from .db import Database
from .importers import SOURCE_ORDER, source_info
from .importers.base import ImportedItem
from .matching import duplicate_reason, levenshtein, loose_key, matches_query, strict_key

MANUAL_PREFIX = "manual:"
# Your own record of a game: (key, label). Not set is NULL in the database.
PLAY_STATUSES = [("backlog", "Backlog"), ("playing", "Playing"), ("played", "Played"), ("dropped", "Dropped")]
PLAY_STATUS_KEYS = frozenset(k for k, _ in PLAY_STATUSES)
MAX_COLLECTION_NAME = 40
MERGE_LOG_KEEP = 200  # merges remembered so they can be undone
# Sources whose import lists every picture an entry has (RetroManager reads its
# media folders each sync), so a picture missing from an import has been removed.
WHOLE_IMAGE_SOURCES = frozenset({"retro"})


@dataclass
class ApplyResult:
    added: int = 0
    updated: int = 0
    removed: int = 0


@dataclass
class Game:
    id: int
    title: str
    kind: str
    parent_id: int | None
    year: int | None
    genre: str | None
    developer: str | None
    description: str | None
    cover_url: str | None
    system: str | None
    igdb_id: int | None = None
    play_status: str | None = None
    release_date: str | None = None
    genres: list[str] = field(default_factory=list)  # from IGDB; else just ``genre``
    rating: float | None = None
    rating_count: int | None = None
    similar: list[tuple[int, str]] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    collections: set[int] = field(default_factory=set)
    pictures: dict[tuple[str, int], Picture] = field(default_factory=dict)
    proton: protondb.Rating | None = None  # kept ProtonDB rating, if it was looked up

    def picture(self, kind: str, n: int = 0) -> Picture | None:
        return self.pictures.get((kind, n))

    @property
    def cover_src(self) -> str | None:
        """The cover kept on the server. Pages never load pictures from elsewhere."""
        pic = self.picture("cover")
        return pic.url if pic else None

    @property
    def cover_thumb_src(self) -> str | None:
        """A small copy of the cover, for the list's rows."""
        src = self.cover_src
        return src + "&size=thumb" if src else None

    @property
    def banner_src(self) -> str | None:
        """A wide picture for a list row: the store header, else the cover."""
        pic = self.picture("header")
        return pic.url if pic else self.cover_src

    @property
    def screenshots(self) -> list[Picture]:
        return [p for (k, _), p in sorted(self.pictures.items()) if k == "screenshot"]

    @property
    def art_credits(self) -> list[str]:
        """Where the pictures came from, for the game page."""
        from .art.service import SOURCE_LABELS

        seen: list[str] = []
        for p in self.pictures.values():
            label = SOURCE_LABELS.get(p.source) or source_info(p.source)["label"]
            if label not in seen:
                seen.append(label)
        return seen

    @cached_property  # asked many times per game while drawing the Library
    def sources(self) -> list[str]:
        seen: list[str] = []
        for e in self.entries:
            if e["source"] not in seen:
                seen.append(e["source"])
        return sorted(seen, key=lambda s: SOURCE_ORDER.index(s) if s in SOURCE_ORDER else 99)

    def _chips(self, owned_only: bool) -> list[dict[str, str]]:
        """One chip per source, except RetroManager: one per system ("RM - GBA"), so a game
        on two systems shows two. An entry saved before systems were kept has no system and
        gets the plain RetroManager chip until the next sync."""
        from .importers.retromanager import entry_system, system_short

        out: list[dict[str, str]] = []
        for s in self.sources:
            ents = [
                e for e in self.entries if e["source"] == s and (not owned_only or e["status"] == "owned")
            ]
            if not ents:
                continue
            if s != "retro":
                out.append({"key": s, "text": source_info(s)["short"]})
                continue
            shorts = sorted({system_short(entry_system(e["external_id"])) for e in ents} - {""})
            for short in shorts or [""]:
                out.append({"key": s, "text": f"RM - {short}" if short else source_info(s)["short"]})
        return out

    @property
    def chips(self) -> list[dict[str, str]]:
        return self._chips(False)

    @property
    def owned_chips(self) -> list[dict[str, str]]:
        return self._chips(True)

    @property
    def owned_sources(self) -> list[str]:
        return [
            s for s in self.sources if any(e["source"] == s and e["status"] == "owned" for e in self.entries)
        ]

    @property
    def owned(self) -> bool:
        return any(e["status"] == "owned" for e in self.entries)

    @property
    def wishlist_only(self) -> bool:
        return bool(self.entries) and not self.owned

    @property
    def playtime_known(self) -> bool:
        """True when a source that tracks time played (Steam, PlayStation) has this game."""
        return any(e.get("playtime_minutes") is not None for e in self.entries if e["status"] == "owned")

    @property
    def playtime(self) -> int:
        """Minutes played, added up over every store that reports it."""
        return sum(e.get("playtime_minutes") or 0 for e in self.entries if e["status"] == "owned")

    @property
    def unplayed(self) -> bool:
        return self.playtime_known and self.playtime == 0

    @property
    def last_played(self) -> str | None:
        return max((e["last_played"] for e in self.entries if e.get("last_played")), default=None)

    @property
    def groups(self) -> set[str]:
        return {source_info(s)["group"] for s in self.sources}


def _json_list(value) -> list:
    try:
        out = json.loads(value) if value else []
    except ValueError:
        return []
    return out if isinstance(out, list) else []


def _game_from_row(row: sqlite3.Row) -> Game:
    keys = row.keys()
    genres = [str(x) for x in _json_list(row["genres"] if "genres" in keys else None) if x]
    if not genres and row["genre"]:
        genres = [row["genre"]]
    similar = [
        (int(x[0]), str(x[1]))
        for x in _json_list(row["similar"] if "similar" in keys else None)
        if isinstance(x, list) and len(x) == 2 and isinstance(x[0], int)
    ]
    return Game(
        id=row["id"],
        title=row["title"],
        kind=row["kind"],
        parent_id=row["parent_id"],
        year=row["year"],
        genre=row["genre"],
        developer=row["developer"],
        description=row["description"],
        cover_url=row["cover_url"],
        system=row["system"],
        igdb_id=row["igdb_id"] if "igdb_id" in keys else None,
        play_status=row["play_status"] if "play_status" in keys else None,
        release_date=row["release_date"] if "release_date" in keys else None,
        genres=genres,
        rating=row["rating"] if "rating" in keys else None,
        rating_count=row["rating_count"] if "rating_count" in keys else None,
        similar=similar,
    )


class Library:
    def __init__(self, db: Database):
        self.db = db
        self._dupe_count: tuple[tuple, int] | None = None

    def forget_caches(self) -> None:
        """After the whole database was replaced (a restore)."""
        self._dupe_count = None

    # ------------------------------------------------------------------ reads
    def all_games(self, kind: str | None = "game") -> list[Game]:
        sql = "SELECT * FROM games" + (" WHERE kind = ?" if kind else "")
        games = {r["id"]: _game_from_row(r) for r in self.db.query(sql, (kind,) if kind else ())}
        for e in self.db.query("SELECT * FROM entries ORDER BY source, id"):
            if e["game_id"] in games:
                games[e["game_id"]].entries.append(dict(e))
        for game_id, pictures in load_pictures(self.db).items():
            if game_id in games:
                games[game_id].pictures = pictures
        for r in self.db.query("SELECT game_id, collection_id FROM game_collections"):
            if r["game_id"] in games:
                games[r["game_id"]].collections.add(r["collection_id"])
        for game_id, rating in protondb.load(self.db).items():
            if game_id in games:
                games[game_id].proton = rating
        return [g for g in games.values() if g.entries]

    def get(self, game_id: int) -> Game | None:
        row = self.db.one("SELECT * FROM games WHERE id = ?", (game_id,))
        if row is None:
            return None
        game = _game_from_row(row)
        game.entries = [
            dict(e) for e in self.db.query("SELECT * FROM entries WHERE game_id = ? ORDER BY id", (game_id,))
        ]
        game.pictures = load_pictures(self.db, game_id).get(game_id, {})
        game.collections = {
            r["collection_id"]
            for r in self.db.query("SELECT collection_id FROM game_collections WHERE game_id = ?", (game_id,))
        }
        game.proton = protondb.load(self.db, game_id).get(game_id)
        return game

    # ------------------------------------------------- your lists and status
    def set_play_status(self, game_id: int, status: str | None) -> None:
        self.db.execute(
            "UPDATE games SET play_status = ? WHERE id = ?",
            (status if status in PLAY_STATUS_KEYS else None, game_id),
        )

    def collections(self) -> list[dict]:
        """Every collection with how many games are on it, by name."""
        rows = self.db.query(
            "SELECT c.id, c.name, COUNT(gc.game_id) AS n FROM collections c "
            "LEFT JOIN game_collections gc ON gc.collection_id = c.id "
            "GROUP BY c.id ORDER BY c.name COLLATE NOCASE"
        )
        return [dict(r) for r in rows]

    def collection(self, collection_id: int) -> dict | None:
        row = self.db.one("SELECT id, name FROM collections WHERE id = ?", (collection_id,))
        return dict(row) if row else None

    def add_collection(self, name: str) -> int:
        """Make a collection, or return the one with that name already. Raises ValueError."""
        name = clean_name(name)
        row = self.db.one("SELECT id FROM collections WHERE name = ?", (name,))
        if row:
            return row["id"]
        return self.db.execute("INSERT INTO collections(name) VALUES (?)", (name,)).lastrowid

    def rename_collection(self, collection_id: int, name: str) -> None:
        name = clean_name(name)
        clash = self.db.one("SELECT id FROM collections WHERE name = ? AND id != ?", (name, collection_id))
        if clash:
            raise ValueError(f"There is already a collection called {name}.")
        self.db.execute("UPDATE collections SET name = ? WHERE id = ?", (name, collection_id))

    def delete_collection(self, collection_id: int) -> None:
        """The collection goes; its games stay in the library."""
        self.db.execute("DELETE FROM collections WHERE id = ?", (collection_id,))

    def set_collections(self, game_id: int, collection_ids: set[int]) -> None:
        known = {r["id"] for r in self.db.query("SELECT id FROM collections")}
        with self.db.tx() as c:
            c.execute("DELETE FROM game_collections WHERE game_id = ?", (game_id,))
            c.executemany(
                "INSERT INTO game_collections(game_id, collection_id) VALUES (?, ?)",
                [(game_id, cid) for cid in sorted(collection_ids & known)],
            )

    def dlc_for(self, game_id: int) -> list[dict]:
        """Owned or wishlisted DLC from importers, plus DLC known from metadata.

        Each row has ``state``: owned, wishlist, missing (a store that reports
        DLC has the game and doesn't list it) or unknown (the game is owned only
        where the store can't say which DLC you have). ``by_hand`` marks DLC you
        said you own."""
        out: list[dict] = []
        seen: set[str] = set()
        for row in self.db.query(
            "SELECT * FROM games WHERE parent_id = ? AND kind = 'dlc' ORDER BY title", (game_id,)
        ):
            dlc = self.get(row["id"])
            if dlc is None or not dlc.entries:
                continue
            seen.add(strict_key(dlc.title))
            out.append(
                {
                    "name": dlc.title,
                    "key": strict_key(dlc.title),
                    "kind": "DLC",
                    "owned": dlc.owned,
                    "wishlist": dlc.wishlist_only,
                    "state": "owned" if dlc.owned else "wishlist",
                    "by_hand": False,
                    "sources": dlc.sources,
                }
            )
        base = self.get(game_id)
        quiet = bool(base and self.dlc_quiet_sources(base) and not self.dlc_reporting_sources(base))
        marks = self.dlc_marks(game_id)
        for row in self.db.query("SELECT * FROM known_dlc WHERE game_id = ? ORDER BY name", (game_id,)):
            key = strict_key(row["name"])
            if key in seen:
                continue
            seen.add(key)
            by_hand = key in marks
            state = "owned" if by_hand else ("unknown" if quiet else "missing")
            out.append(
                {
                    "name": row["name"],
                    "key": key,
                    "kind": row["kind"],
                    "owned": by_hand,
                    "wishlist": False,
                    "state": state,
                    "by_hand": by_hand,
                    "sources": [],
                }
            )
        return out

    @staticmethod
    def dlc_reporting_sources(g: Game) -> list[str]:
        """Stores that own this game and tell GameManager which of its DLC you own."""
        from .importers import IMPORTERS

        # A game added by hand says nothing about its DLC, whatever the source.
        listed = {
            e["source"]
            for e in g.entries
            if e["status"] == "owned" and not e["external_id"].startswith(MANUAL_PREFIX)
        }
        return [s for s in g.owned_sources if s in listed and s in IMPORTERS and IMPORTERS[s].supports_dlc]

    @staticmethod
    def dlc_quiet_sources(g: Game) -> list[str]:
        """Stores that own this game but can't say which DLC you own (Steam, Xbox...)."""

        reporting = Library.dlc_reporting_sources(g)
        return [s for s in g.owned_sources if s not in reporting]

    def dlc_marks(self, game_id: int) -> set[str]:
        return {r["key"] for r in self.db.query("SELECT key FROM dlc_marks WHERE game_id = ?", (game_id,))}

    def set_dlc_owned(self, game_id: int, name: str, owned: bool) -> bool:
        """Say you own (or don't own) a DLC the store can't report. Only DLC known
        for this game can be marked. Returns False if it isn't one."""
        key = strict_key(name)
        known = {
            strict_key(r["name"])
            for r in self.db.query("SELECT name FROM known_dlc WHERE game_id = ?", (game_id,))
        }
        if not key or key not in known:
            return False
        if owned:
            self.db.execute("INSERT OR IGNORE INTO dlc_marks(game_id, key) VALUES (?, ?)", (game_id, key))
        else:
            self.db.execute("DELETE FROM dlc_marks WHERE game_id = ? AND key = ?", (game_id, key))
        return True

    def source_count(self, source: str) -> int:
        """Games (not DLC) with at least one entry from a source."""
        row = self.db.one(
            "SELECT COUNT(DISTINCT e.game_id) AS n FROM entries e JOIN games g ON g.id = e.game_id "
            "WHERE g.kind = 'game' AND e.source = ?",
            (source,),
        )
        return row["n"] if row else 0

    def dlc_counts(self) -> dict[int, int]:
        """Owned DLC per base game: imported from a store, or marked by hand."""
        counts: dict[int, int] = {}
        for row in self.db.query(
            "SELECT g.parent_id AS pid, COUNT(DISTINCT g.id) AS n FROM games g JOIN entries e ON e.game_id = g.id "
            "WHERE g.kind = 'dlc' AND g.parent_id IS NOT NULL AND e.status = 'owned' GROUP BY g.parent_id"
        ):
            counts[row["pid"]] = row["n"]
        imported = {
            (r["parent_id"], r["strict_key"])
            for r in self.db.query(
                "SELECT DISTINCT g.parent_id, g.strict_key FROM games g JOIN entries e ON e.game_id = g.id "
                "WHERE g.kind = 'dlc' AND g.parent_id IS NOT NULL"
            )
        }
        for row in self.db.query("SELECT game_id, key FROM dlc_marks"):
            if (row["game_id"], row["key"]) not in imported:
                counts[row["game_id"]] = counts.get(row["game_id"], 0) + 1
        return counts

    def search(
        self,
        games: list[Game],
        *,
        q: str = "",
        own: str = "owned",
        group: str = "all",
        sources: list[str] | None = None,
        sort: str = "title",
        status: str = "",
        collection: int | None = None,
        genre: str = "",
        decade: str = "",
        rating: int = 0,
        linux: str = "",
    ) -> list[Game]:
        out = []
        genre_low = genre.strip().lower()
        for g in games:
            if genre_low and genre_low not in {x.lower() for x in g.genres}:
                continue
            if decade and not in_decade(g.year, decade):
                continue
            if rating and (g.rating is None or g.rating < rating):
                continue
            if linux and not protondb.passes(g, linux):
                continue
            if status == "none" and g.play_status:
                continue
            if status == "unplayed" and not g.unplayed:
                continue
            if status in PLAY_STATUS_KEYS and g.play_status != status:
                continue
            if collection is not None and collection not in g.collections:
                continue
            if own == "owned" and not g.owned:
                continue
            if own == "wish" and not g.wishlist_only:
                continue
            if group != "all" and group not in g.groups:
                continue
            if sources and not any(s in g.sources for s in sources):
                continue
            if q and not matches_query(q, g.title, g.genre or "", g.developer or "", g.system or ""):
                continue
            out.append(g)
        if sort == "year":
            out.sort(key=lambda g: (-(g.year or 0), -_date_num(g), g.title.lower()))
        elif sort == "oldest":
            # Games with no known year go last.
            out.sort(key=lambda g: (g.year is None, g.year or 0, _date_num(g), g.title.lower()))
        elif sort == "rating":
            out.sort(
                key=lambda g: (g.rating is None, -(g.rating or 0), -(g.rating_count or 0), g.title.lower())
            )
        elif sort == "played":
            out.sort(key=lambda g: (-g.playtime, g.title.lower()))
        elif sort == "sources":
            out.sort(key=lambda g: (-len(g.sources), g.title.lower()))
        else:
            out.sort(key=lambda g: strict_key(g.title))
        return out

    def check(self, query: str) -> tuple[list[Game], list[Game]]:
        """'Do I own it?': matches ignoring edition names, plus 'did you mean' suggestions."""
        key = loose_key(query) or strict_key(query)
        if len(key) < 2:
            return [], []
        games = self.all_games()
        hits = [
            g
            for g in games
            if key in loose_key(g.title)
            or (len(key) >= 4 and loose_key(g.title) and loose_key(g.title) in key)
        ]
        hits.sort(key=lambda g: (not g.owned, g.title.lower()))
        if hits:
            return hits, []
        scored = []
        for g in games:
            lk = loose_key(g.title)
            if not lk:
                continue
            dist = min([levenshtein(key, lk)] + [levenshtein(key, w) + 1 for w in lk.split()])
            scored.append((dist, g))
        scored.sort(key=lambda x: (x[0], x[1].title))
        limit = max(3, len(key) // 2)
        return [], [g for d, g in scored[:3] if d <= limit]

    def duplicate_pairs(self) -> list[dict]:
        decided = {(r["a_id"], r["b_id"]) for r in self.db.query("SELECT a_id, b_id FROM dupe_decisions")}
        games = self.all_games()
        # Only titles that start alike, or share an IGDB id, are compared.
        buckets: dict[str, list[Game]] = {}
        for g in games:
            k = (loose_key(g.title) or strict_key(g.title)).replace(" ", "")
            buckets.setdefault(k[:3], []).append(g)
            if g.igdb_id:
                buckets.setdefault(f"igdb:{g.igdb_id}", []).append(g)
        pairs = []
        seen: set[tuple[int, int]] = set()
        for bucket in buckets.values():
            for i, a in enumerate(bucket):
                for b in bucket[i + 1 :]:
                    lo, hi = sorted((a.id, b.id))
                    if (lo, hi) in decided or (lo, hi) in seen:
                        continue
                    seen.add((lo, hi))
                    found = duplicate_reason(
                        a.title, b.title, year_a=a.year, year_b=b.year, igdb_a=a.igdb_id, igdb_b=b.igdb_id
                    )
                    if not found:
                        continue
                    keep, drop = (a, b) if len(a.title) <= len(b.title) else (b, a)
                    pairs.append({"score": found[0], "reason": found[1], "keep": keep, "drop": drop})
        pairs.sort(key=lambda p: (-p["score"], p["keep"].title.lower()))
        return pairs

    def duplicate_count(self) -> int:
        """How many pairs wait for review, for the menu badge on every page.

        Finding pairs compares titles, which is slow in a big library, so the
        answer is kept until the set of games or the decisions change. Titles
        never change once a game exists, so ids and counts are enough to tell.
        """
        row = self.db.one(
            "SELECT (SELECT COUNT(*) FROM games) AS n, (SELECT TOTAL(id) FROM games) AS s, "
            "(SELECT MAX(id) FROM games) AS m, (SELECT COUNT(*) FROM dupe_decisions) AS d"
        )
        key = tuple(row) if row else ()
        if self._dupe_count is None or self._dupe_count[0] != key:
            self._dupe_count = (key, len(self.duplicate_pairs()))
        return self._dupe_count[1]

    # ----------------------------------------------------------------- writes
    def merge(self, keep_id: int, drop_id: int) -> bool:
        if keep_id == drop_id:
            return False
        with self.db.tx() as c:
            keep = c.execute("SELECT * FROM games WHERE id = ?", (keep_id,)).fetchone()
            drop = c.execute("SELECT * FROM games WHERE id = ?", (drop_id,)).fetchone()
            if not keep or not drop:
                return False
            snapshot = self._merge_snapshot(c, keep, drop)
            c.execute("UPDATE entries SET game_id = ? WHERE game_id = ?", (keep_id, drop_id))
            c.execute("UPDATE games SET parent_id = ? WHERE parent_id = ?", (keep_id, drop_id))
            # Your own lists and status go with the game you keep.
            c.execute(
                "INSERT OR IGNORE INTO game_collections(game_id, collection_id) "
                "SELECT ?, collection_id FROM game_collections WHERE game_id = ?",
                (keep_id, drop_id),
            )
            c.execute(
                "INSERT OR IGNORE INTO price_alerts(game_id, target, currency) "
                "SELECT ?, target, currency FROM price_alerts WHERE game_id = ?",
                (keep_id, drop_id),
            )
            c.execute(
                "UPDATE games SET play_status = COALESCE(play_status, "
                "(SELECT play_status FROM games WHERE id = ?)) WHERE id = ?",
                (drop_id, keep_id),
            )
            c.execute(
                "INSERT OR IGNORE INTO known_dlc(game_id, name, kind) "
                "SELECT ?, name, kind FROM known_dlc WHERE game_id = ?",
                (keep_id, drop_id),
            )
            c.execute(
                "INSERT OR IGNORE INTO dlc_marks(game_id, key) SELECT ?, key FROM dlc_marks WHERE game_id = ?",
                (keep_id, drop_id),
            )
            c.execute("DELETE FROM games WHERE id = ?", (drop_id,))
            # The other game's entries may offer pictures or details this one lacks.
            c.execute(
                "UPDATE games SET store_checked_at = NULL, art_checked_at = NULL WHERE id = ?", (keep_id,)
            )
            c.execute(
                "INSERT INTO merge_log(keep_id, drop_id, keep_title, drop_title, snapshot) VALUES (?, ?, ?, ?, ?)",
                (keep_id, drop_id, keep["title"], drop["title"], json.dumps(snapshot)),
            )
            c.execute(
                "DELETE FROM merge_log WHERE id NOT IN (SELECT id FROM merge_log ORDER BY id DESC LIMIT ?)",
                (MERGE_LOG_KEEP,),
            )
        return True

    @staticmethod
    def _merge_snapshot(c: sqlite3.Connection, keep: sqlite3.Row, drop: sqlite3.Row) -> dict:
        """What undoing a merge needs: the dropped game and which rows were its own."""

        def rows(sql: str, game_id: int) -> list[dict]:
            return [dict(r) for r in c.execute(sql, (game_id,))]

        def keys(sql: str, game_id: int) -> list:
            return [r[0] for r in c.execute(sql, (game_id,))]

        keep_id, drop_id = keep["id"], drop["id"]
        keep_cols = set(keys("SELECT collection_id FROM game_collections WHERE game_id = ?", keep_id))
        keep_dlc = set(keys("SELECT name FROM known_dlc WHERE game_id = ?", keep_id))
        keep_marks = set(keys("SELECT key FROM dlc_marks WHERE game_id = ?", keep_id))
        drop_cols = keys("SELECT collection_id FROM game_collections WHERE game_id = ?", drop_id)
        drop_dlc = rows("SELECT name, kind FROM known_dlc WHERE game_id = ?", drop_id)
        drop_marks = keys("SELECT key FROM dlc_marks WHERE game_id = ?", drop_id)
        alert = rows("SELECT * FROM price_alerts WHERE game_id = ?", drop_id)
        keep_had_alert = bool(
            c.execute("SELECT 1 FROM price_alerts WHERE game_id = ?", (keep_id,)).fetchone()
        )
        return {
            "game": dict(drop),
            "entries": keys("SELECT id FROM entries WHERE game_id = ?", drop_id),
            "children": keys("SELECT id FROM games WHERE parent_id = ?", drop_id),
            "collections": drop_cols,
            "known_dlc": drop_dlc,
            "dlc_marks": drop_marks,
            "price_alert": alert[0] if alert else None,
            "art_choices": rows("SELECT kind, source FROM art_choices WHERE game_id = ?", drop_id),
            # Rows the merge adds to the kept game, taken off again on undo.
            "added": {
                "collections": [x for x in drop_cols if x not in keep_cols],
                "known_dlc": [d["name"] for d in drop_dlc if d["name"] not in keep_dlc],
                "dlc_marks": [k for k in drop_marks if k not in keep_marks],
                "price_alert": bool(alert) and not keep_had_alert,
                "play_status": keep["play_status"] is None and drop["play_status"] is not None,
            },
        }

    def recent_merges(self, limit: int = 20) -> list[dict]:
        """Merges that can still be undone, newest first."""
        out = []
        for r in self.db.query(
            "SELECT m.id, m.keep_id, m.keep_title, m.drop_title, m.merged_at FROM merge_log m "
            "JOIN games g ON g.id = m.keep_id ORDER BY m.id DESC LIMIT ?",
            (limit,),
        ):
            out.append(dict(r))
        return out

    def undo_merge(self, merge_id: int) -> tuple[bool, str]:
        """Split a merged game back into the two games it was.

        The game merged away comes back with its entries, lists, price alert,
        DLC marks and picture choices, and the pair is marked as kept separate
        so it is not offered again. Entries a store has since stopped
        reporting stay gone.
        """
        with self.db.tx() as c:
            log = c.execute("SELECT * FROM merge_log WHERE id = ?", (merge_id,)).fetchone()
            if not log:
                return False, "That merge can no longer be undone."
            keep_id = log["keep_id"]
            if not c.execute("SELECT 1 FROM games WHERE id = ?", (keep_id,)).fetchone():
                return False, f"“{log['keep_title']}” was merged again or removed. Undo that first."
            snap = json.loads(log["snapshot"])
            moved = (
                [
                    r[0]
                    for r in c.execute(
                        f"SELECT id FROM entries WHERE game_id = ? AND id IN ({','.join('?' * len(snap['entries']))})",
                        (keep_id, *snap["entries"]),
                    )
                ]
                if snap["entries"]
                else []
            )
            if not moved:
                c.execute("DELETE FROM merge_log WHERE id = ?", (merge_id,))
                return (
                    False,
                    f"The stores no longer list “{log['drop_title']}”, so there is nothing to split off.",
                )

            have = {r["name"] for r in c.execute("PRAGMA table_info(games)")}
            game = {k: v for k, v in snap["game"].items() if k in have}
            game["art_checked_at"] = None
            game["store_checked_at"] = None
            if (
                game.get("parent_id") is not None
                and not c.execute("SELECT 1 FROM games WHERE id = ?", (game["parent_id"],)).fetchone()
            ):
                game["parent_id"] = None
            if c.execute("SELECT 1 FROM games WHERE id = ?", (game["id"],)).fetchone():
                del game["id"]  # a newer game took its number
            cols = list(game)
            cur = c.execute(
                f"INSERT INTO games({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [game[k] for k in cols],
            )
            new_id = cur.lastrowid

            c.executemany("UPDATE entries SET game_id = ? WHERE id = ?", [(new_id, e) for e in moved])
            c.executemany(
                "UPDATE games SET parent_id = ? WHERE id = ? AND parent_id = ?",
                [(new_id, g, keep_id) for g in snap["children"]],
            )
            c.executemany(
                "INSERT OR IGNORE INTO game_collections(game_id, collection_id) "
                "SELECT ?, id FROM collections WHERE id = ?",
                [(new_id, x) for x in snap["collections"]],
            )
            c.executemany(
                "INSERT OR IGNORE INTO known_dlc(game_id, name, kind) VALUES (?, ?, ?)",
                [(new_id, d["name"], d["kind"]) for d in snap["known_dlc"]],
            )
            c.executemany(
                "INSERT OR IGNORE INTO dlc_marks(game_id, key) VALUES (?, ?)",
                [(new_id, k) for k in snap["dlc_marks"]],
            )
            c.executemany(
                "INSERT OR IGNORE INTO art_choices(game_id, kind, source) VALUES (?, ?, ?)",
                [(new_id, a["kind"], a["source"]) for a in snap["art_choices"]],
            )
            alert = snap.get("price_alert")
            if alert:
                alert = {**alert, "game_id": new_id}
                c.execute(
                    f"INSERT OR IGNORE INTO price_alerts({', '.join(alert)}) VALUES ({', '.join('?' * len(alert))})",
                    list(alert.values()),
                )

            added = snap["added"]
            c.executemany(
                "DELETE FROM game_collections WHERE game_id = ? AND collection_id = ?",
                [(keep_id, x) for x in added["collections"]],
            )
            c.executemany(
                "DELETE FROM known_dlc WHERE game_id = ? AND name = ?",
                [(keep_id, n) for n in added["known_dlc"]],
            )
            c.executemany(
                "DELETE FROM dlc_marks WHERE game_id = ? AND key = ?",
                [(keep_id, k) for k in added["dlc_marks"]],
            )
            if added["price_alert"]:
                c.execute("DELETE FROM price_alerts WHERE game_id = ?", (keep_id,))
            if added["play_status"]:
                c.execute(
                    "UPDATE games SET play_status = NULL WHERE id = ? AND play_status = ?",
                    (keep_id, snap["game"]["play_status"]),
                )
            c.execute(
                "UPDATE games SET store_checked_at = NULL, art_checked_at = NULL WHERE id = ?", (keep_id,)
            )
            lo, hi = sorted((keep_id, new_id))
            c.execute(
                "INSERT OR REPLACE INTO dupe_decisions(a_id, b_id, decision) VALUES (?, ?, 'separate')",
                (lo, hi),
            )
            c.execute("DELETE FROM merge_log WHERE id = ?", (merge_id,))
            # If every entry of the kept game came from the other one, it is empty now.
            self._drop_if_orphan(c, keep_id)
        return True, f"Undone. “{log['drop_title']}” is its own game again, and the pair is kept separate."

    def keep_separate(self, a_id: int, b_id: int) -> None:
        lo, hi = sorted((a_id, b_id))
        self.db.execute(
            "INSERT OR REPLACE INTO dupe_decisions(a_id, b_id, decision) VALUES (?, ?, 'separate')", (lo, hi)
        )

    def kept_separate(self) -> list[dict]:
        """Pairs you chose to keep apart, newest first. Pairs whose games are gone are tidied away."""
        self.db.execute(
            "DELETE FROM dupe_decisions WHERE a_id NOT IN (SELECT id FROM games) "
            "OR b_id NOT IN (SELECT id FROM games)"
        )
        rows = self.db.query(
            "SELECT d.a_id, d.b_id, a.title AS a_title, b.title AS b_title FROM dupe_decisions d "
            "JOIN games a ON a.id = d.a_id JOIN games b ON b.id = d.b_id "
            "WHERE d.decision = 'separate' ORDER BY d.rowid DESC"
        )
        return [dict(r) for r in rows]

    def allow_pair_again(self, a_id: int, b_id: int) -> None:
        """Forget a "keep separate" choice, so the pair can be offered again."""
        lo, hi = sorted((a_id, b_id))
        self.db.execute("DELETE FROM dupe_decisions WHERE a_id = ? AND b_id = ?", (lo, hi))

    def add_manual(self, title: str, source: str, status: str = "owned", platform: str | None = None) -> int:
        title = title.strip()
        if not title:
            raise ValueError("Title is required")
        item = ImportedItem(
            external_id=MANUAL_PREFIX + uuid.uuid4().hex, title=title, status=status, platform=platform
        )
        with self.db.tx() as c:
            game_id = self._attach(c, source, item, {})
        return game_id

    def remove_entry(self, entry_id: int) -> None:
        with self.db.tx() as c:
            row = c.execute("SELECT game_id FROM entries WHERE id = ?", (entry_id,)).fetchone()
            c.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
            if row:
                self._drop_if_orphan(c, row["game_id"])

    def apply_import(self, source: str, items: list[ImportedItem]) -> ApplyResult:
        """Make the database match one source's latest import.

        Existing entries keep the game they are attached to (so merges stick).
        New entries join a game with the same title, or a new game. Entries the
        source no longer reports are removed, except manual ones.
        """
        res = ApplyResult()
        ext_to_game: dict[str, int] = {}
        with self.db.tx() as c:
            seen: set[str] = set()
            # Base games first so DLC can find its parent.
            for item in sorted(items, key=lambda i: i.kind == "dlc"):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                existing = c.execute(
                    "SELECT id, game_id FROM entries WHERE source = ? AND external_id = ?",
                    (source, item.external_id),
                ).fetchone()
                if existing:
                    c.execute(
                        "UPDATE entries SET title = ?, status = ?, store_url = ?, platform = ?, "
                        "last_seen_at = datetime('now') WHERE id = ?",
                        (item.title, item.status, item.store_url, item.platform, existing["id"]),
                    )
                    self._offer_images(
                        c,
                        existing["id"],
                        existing["game_id"],
                        item.images,
                        replace=source in WHOLE_IMAGE_SOURCES,
                    )
                    ext_to_game[item.external_id] = existing["game_id"]
                    res.updated += 1
                else:
                    ext_to_game[item.external_id] = self._attach(c, source, item, ext_to_game)
                    res.added += 1
            c.executemany(
                "UPDATE entries SET playtime_minutes = ?, last_played = COALESCE(?, last_played) "
                "WHERE source = ? AND external_id = ?",
                [
                    (max(0, int(i.playtime_minutes)), i.last_played, source, i.external_id)
                    for i in items
                    if i.playtime_minutes is not None
                ],
            )
            stale = [
                r
                for r in c.execute("SELECT id, game_id, external_id FROM entries WHERE source = ?", (source,))
                if r["external_id"] not in seen and not r["external_id"].startswith(MANUAL_PREFIX)
            ]
            for r in stale:
                c.execute("DELETE FROM entries WHERE id = ?", (r["id"],))
                self._drop_if_orphan(c, r["game_id"])
                res.removed += 1
        return res

    def _attach(
        self, c: sqlite3.Connection, source: str, item: ImportedItem, ext_to_game: dict[str, int]
    ) -> int:
        key = strict_key(item.title)
        parent_id = ext_to_game.get(item.parent_external_id) if item.parent_external_id else None
        if item.parent_external_id and parent_id is None:
            row = c.execute(
                "SELECT game_id FROM entries WHERE source = ? AND external_id = ?",
                (source, item.parent_external_id),
            ).fetchone()
            parent_id = row["game_id"] if row else None
        if item.kind == "dlc" and parent_id is None and item.parent_title:
            row = c.execute(
                "SELECT id FROM games WHERE strict_key = ? AND kind = 'game' ORDER BY id LIMIT 1",
                (strict_key(item.parent_title),),
            ).fetchone()
            parent_id = row["id"] if row else None
        row = c.execute(
            "SELECT id FROM games WHERE strict_key = ? AND kind = ? ORDER BY id LIMIT 1", (key, item.kind)
        ).fetchone()
        if row:
            game_id = row["id"]
            c.execute(
                "UPDATE games SET year = COALESCE(year, ?), system = COALESCE(system, ?), genre = COALESCE(genre, ?), "
                "developer = COALESCE(developer, ?), description = COALESCE(description, ?), "
                "parent_id = COALESCE(parent_id, ?) WHERE id = ?",
                (item.year, item.platform, item.genre, item.developer, item.description, parent_id, game_id),
            )
        else:
            game_id = c.execute(
                "INSERT INTO games(title, strict_key, kind, parent_id, year, system, genre, developer, description) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item.title,
                    key,
                    item.kind,
                    parent_id,
                    item.year,
                    item.platform,
                    item.genre,
                    item.developer,
                    item.description,
                ),
            ).lastrowid
        c.execute(
            "INSERT INTO entries(game_id, source, external_id, title, status, store_url, platform, images) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                game_id,
                source,
                item.external_id,
                item.title,
                item.status,
                item.store_url,
                item.platform,
                json.dumps(item.images, sort_keys=True) if item.images else None,
            ),
        )
        # A new entry may bring pictures or details: look at the game again.
        c.execute("UPDATE games SET store_checked_at = NULL, art_checked_at = NULL WHERE id = ?", (game_id,))
        return game_id

    @staticmethod
    def _offer_images(
        c: sqlite3.Connection, entry_id: int, game_id: int, images: dict[str, str], *, replace: bool = False
    ) -> None:
        """Keep the pictures an import offers for an entry, keeping extras found later
        (screenshots from a store page), and look again when they change. With
        ``replace`` the import lists every picture the source has, so one it no
        longer lists is forgotten."""
        if not images:
            return
        row = c.execute("SELECT images FROM entries WHERE id = ?", (entry_id,)).fetchone()
        try:
            current = json.loads(row["images"]) if row and row["images"] else {}
        except ValueError:
            current = {}
        merged = dict(images) if replace else {**current, **images}
        if merged != current:
            c.execute(
                "UPDATE entries SET images = ? WHERE id = ?", (json.dumps(merged, sort_keys=True), entry_id)
            )
            c.execute("UPDATE games SET art_checked_at = NULL WHERE id = ?", (game_id,))

    @staticmethod
    def _drop_if_orphan(c: sqlite3.Connection, game_id: int) -> None:
        if not c.execute("SELECT 1 FROM entries WHERE game_id = ? LIMIT 1", (game_id,)).fetchone():
            c.execute("UPDATE games SET parent_id = NULL WHERE parent_id = ?", (game_id,))
            c.execute("DELETE FROM games WHERE id = ?", (game_id,))

    def set_metadata(
        self,
        game_id: int,
        *,
        igdb_id: int | None,
        year: int | None,
        genre: str | None,
        developer: str | None,
        description: str | None,
        cover_url: str | None,
        dlc: list[tuple[str, str]],
        images: dict[str, str] | None = None,
        release_date: str | None = None,
        genres: list[str] | None = None,
        rating: float | None = None,
        rating_count: int | None = None,
        similar: list[tuple[int, str]] | None = None,
        version: int = 0,
    ) -> None:
        """IGDB's details. The stores come first, so these only fill empty fields.
        Rating, genres and similar games come only from IGDB, so they are replaced."""
        with self.db.tx() as c:
            c.execute(
                "UPDATE games SET igdb_id = ?, year = COALESCE(year, ?), genre = COALESCE(genre, ?), "
                "developer = COALESCE(developer, ?), description = COALESCE(description, ?), "
                "cover_url = COALESCE(?, cover_url), release_date = ?, genres = ?, rating = ?, "
                "rating_count = ?, similar = ?, meta_version = ?, metadata_at = datetime('now') WHERE id = ?",
                (
                    igdb_id,
                    year,
                    genre,
                    developer,
                    description,
                    cover_url,
                    release_date,
                    json.dumps(genres) if genres else None,
                    rating,
                    rating_count,
                    json.dumps([list(x) for x in similar]) if similar else None,
                    version or None,
                    game_id,
                ),
            )
            if images:
                c.execute(
                    "UPDATE games SET igdb_images = ?, art_checked_at = NULL WHERE id = ?",
                    (json.dumps(images, sort_keys=True), game_id),
                )
            c.execute("DELETE FROM known_dlc WHERE game_id = ?", (game_id,))
            for name, kind in dlc:
                c.execute(
                    "INSERT OR IGNORE INTO known_dlc(game_id, name, kind) VALUES (?, ?, ?)",
                    (game_id, name, kind),
                )

    def games_needing_metadata(self, limit: int = 50, version: int = 0) -> list[sqlite3.Row]:
        """Games never looked up, then games matched before IGDB's newer fields
        (ratings, genres, similar games) were fetched, which are asked again by id."""
        return self.db.query(
            "SELECT id, title, igdb_id FROM games WHERE kind = 'game' AND (metadata_at IS NULL OR "
            "(igdb_id IS NOT NULL AND COALESCE(meta_version, 0) < ?)) "
            "ORDER BY metadata_at IS NOT NULL, id LIMIT ?",
            (version, limit),
        )

    def genre_counts(self, games: list[Game]) -> list[tuple[str, int]]:
        """Every genre in these games with how many have it, most common first."""
        counts: dict[str, int] = {}
        for g in games:
            for name in g.genres:
                counts[name] = counts.get(name, 0) + 1
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))

    def by_igdb_ids(self, ids: list[int]) -> dict[int, int]:
        """{IGDB id: game id} for library games (with entries) matched to these IGDB games."""
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        return {
            r["igdb_id"]: r["id"]
            for r in self.db.query(
                f"SELECT g.id, g.igdb_id FROM games g WHERE g.igdb_id IN ({marks}) "  # noqa: S608 - only ? marks
                "AND EXISTS (SELECT 1 FROM entries e WHERE e.game_id = g.id) ORDER BY g.id DESC",
                tuple(ids),
            )
        }


# Library "Released" filter: decades back to the 1980s, then everything older.
DECADES = [
    ("2020", "2020s"),
    ("2010", "2010s"),
    ("2000", "2000s"),
    ("1990", "1990s"),
    ("1980", "1980s"),
    ("older", "Before 1980"),
]
DECADE_KEYS = frozenset(k for k, _ in DECADES) | {"unknown"}
RATINGS = [(90, "90 and up"), (80, "80 and up"), (70, "70 and up"), (60, "60 and up")]
RATING_KEYS = frozenset(k for k, _ in RATINGS)


def day(value: str | None) -> str:
    """ "2024-01-31" as "31 Jan 2024"; anything else as it is."""
    from datetime import date

    try:
        d = date.fromisoformat(str(value or ""))
    except ValueError:
        return str(value or "")
    return f"{d.day} {d.strftime('%b')} {d.year}"


def in_decade(year: int | None, decade: str) -> bool:
    if decade == "unknown":
        return year is None
    if year is None:
        return False
    if decade == "older":
        return year < 1980
    start = int(decade)
    return start <= year < start + 10


def _date_num(g: Game) -> int:
    """The release date as a sortable number (20240131); 0 if only the year is known."""
    d = (g.release_date or "").replace("-", "")
    return int(d) if d.isdigit() else 0


def clean_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("Give the collection a name.")
    if len(name) > MAX_COLLECTION_NAME:
        raise ValueError(f"Keep the name to {MAX_COLLECTION_NAME} characters.")
    return name


def hours(minutes: int | None) -> str:
    """Time played as people say it: "45 min", "12 h", "1,204 h"."""
    if not minutes:
        return "Not played"
    if minutes < 60:
        return f"{minutes} min"
    h = minutes / 60
    return f"{h:.1f} h" if h < 10 else f"{round(h):,} h"
