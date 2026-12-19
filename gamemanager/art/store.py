"""Pictures kept in the data volume.

Each picture is resized once and saved as WebP:

    <data dir>/media/<game id>/<kind>.webp          cover, hero, logo, header
    <data dir>/media/<game id>/screenshot-<n>.webp  screenshots 1..4

The ``art`` table says where each came from, so the game page can credit it
("Art from Steam"). Nothing here is ever served from the stores directly.
"""

from __future__ import annotations

import io
import os
import shutil
import sqlite3
import warnings
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from ..db import Database

KINDS = ("cover", "hero", "logo", "header", "screenshot")
MAX_SCREENSHOTS = 4
# The largest a kind is kept at (width, height); smaller pictures keep their size.
SIZES = {
    "cover": (600, 900),
    "hero": (1920, 1080),
    "logo": (800, 450),
    "header": (920, 430),
    "screenshot": (1280, 800),
}
MAX_PIXELS = 40_000_000  # refuse anything bigger before decoding it


class ArtError(Exception):
    pass


@dataclass
class Picture:
    game_id: int
    kind: str
    n: int
    source: str
    width: int | None
    height: int | None
    version: str

    @property
    def url(self) -> str:
        return (
            f"/media/{self.game_id}/{self.kind}" + (f"?n={self.n}&" if self.n else "?") + f"v={self.version}"
        )


def to_webp(data: bytes, kind: str) -> tuple[bytes, int, int]:
    """Resize a downloaded picture for its kind and return (webp bytes, width, height)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as img:
                if img.width * img.height > MAX_PIXELS:
                    raise ArtError("the picture is too large")
                img.seek(0)  # first frame of an animated picture
                img.load()
                keep_alpha = img.mode in ("RGBA", "LA", "P") and kind == "logo"
                img = img.convert("RGBA" if keep_alpha else "RGB")
                img.thumbnail(SIZES.get(kind, (1280, 1280)), Image.Resampling.LANCZOS)
                out = io.BytesIO()
                img.save(out, "WEBP", quality=82, method=4)
                return out.getvalue(), img.width, img.height
    except ArtError:
        raise
    except Exception as exc:  # Pillow raises many kinds for a bad file
        raise ArtError(f"not a usable picture ({type(exc).__name__})") from None


class ArtStore:
    def __init__(self, db: Database, data_dir: str):
        self.db = db
        self.root = Path(data_dir) / "media" if data_dir else None

    @property
    def available(self) -> bool:
        return self.root is not None

    @staticmethod
    def filename(kind: str, n: int = 0) -> str:
        return f"{kind}-{n}.webp" if n else f"{kind}.webp"

    def path(self, game_id: int, kind: str, n: int = 0) -> Path | None:
        if not self.root or kind not in KINDS:
            return None
        return self.root / str(int(game_id)) / self.filename(kind, n)

    def save(self, game_id: int, kind: str, n: int, source: str, source_url: str, data: bytes) -> Picture:
        """Resize and keep a downloaded picture. Raises ArtError."""
        target = self.path(game_id, kind, n)
        if target is None:
            raise ArtError("no data folder to keep pictures in")
        webp, width, height = to_webp(data, kind)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".part")
        tmp.write_bytes(webp)
        os.replace(tmp, target)
        rel = target.relative_to(self.root).as_posix()
        self.db.execute(
            "INSERT INTO art(game_id, kind, n, source, source_url, file, width, height, bytes, fetched_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now')) ON CONFLICT(game_id, kind, n) DO UPDATE SET "
            "source = excluded.source, source_url = excluded.source_url, file = excluded.file, "
            "width = excluded.width, height = excluded.height, bytes = excluded.bytes, "
            "fetched_at = excluded.fetched_at",
            (game_id, kind, n, source, source_url, rel, width, height, len(webp)),
        )
        return self.pictures(game_id)[(kind, n)]

    def pictures(self, game_id: int) -> dict[tuple[str, int], Picture]:
        return load_pictures(self.db, game_id).get(game_id, {})

    def usage(self) -> tuple[int, int]:
        """(pictures, bytes) kept."""
        row = self.db.one("SELECT COUNT(*) AS n, COALESCE(SUM(bytes), 0) AS b FROM art")
        return (row["n"], row["b"]) if row else (0, 0)

    def clear(self) -> None:
        """Forget every picture; they are fetched again on the next run."""
        self.db.execute("DELETE FROM art")
        self.db.execute("UPDATE games SET art_checked_at = NULL")
        if self.root and self.root.is_dir():
            shutil.rmtree(self.root, ignore_errors=True)

    def prune(self) -> int:
        """Delete folders of games that no longer exist (merged or removed). Returns how many."""
        if not self.root or not self.root.is_dir():
            return 0
        known = {str(r["id"]) for r in self.db.query("SELECT id FROM games")}
        gone = 0
        for child in self.root.iterdir():
            if child.is_dir() and child.name.isdigit() and child.name not in known:
                shutil.rmtree(child, ignore_errors=True)
                gone += 1
        return gone


def load_pictures(db: Database, game_id: int | None = None) -> dict[int, dict[tuple[str, int], Picture]]:
    """Pictures kept for one game, or for all games, by game id."""
    sql = "SELECT * FROM art" + (" WHERE game_id = ?" if game_id is not None else "") + " ORDER BY kind, n"
    out: dict[int, dict[tuple[str, int], Picture]] = {}
    for r in db.query(sql, (game_id,) if game_id is not None else ()):
        out.setdefault(r["game_id"], {})[(r["kind"], r["n"])] = _picture(r)
    return out


def _picture(r: sqlite3.Row) -> Picture:
    return Picture(
        game_id=r["game_id"],
        kind=r["kind"],
        n=r["n"],
        source=r["source"],
        width=r["width"],
        height=r["height"],
        # Changes whenever the picture does, so browsers may keep it for a year
        version="".join(ch for ch in str(r["fetched_at"]) if ch.isdigit())[2:] + f"{r['bytes'] or 0:x}",
    )
