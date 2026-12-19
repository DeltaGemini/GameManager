"""Game lists uploaded in Settings: Ubisoft Connect, EA app and Nintendo Switch.

Ubisoft, EA and Nintendo offer no API to read a library from, so these sources
take a CSV or JSON file instead. The upload is checked, turned into a small,
uniform list and kept in the data volume (``<data dir>/imports/<source>.json``).
"Sync now" re-applies the kept list; uploading a new file replaces it, and
games missing from the new file leave the library (games added by hand stay).

CSV: a header row naming any of these columns, in any order (only ``title``
is required). Without a recognised header, the first column is the title.

    title, status, type, base_game, store_url, platform

* status: ``owned`` (default) or ``wishlist``
* type: ``game`` (default) or ``dlc``; DLC is linked to ``base_game``
* store_url: an https address of the game's store page (optional)
* platform: e.g. ``Cartridge`` or ``Digital`` (optional)

JSON: a list of objects with the same keys, or ``{"games": [...]}``.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import urlencode, urlsplit

from ..matching import strict_key
from ..vault import StorageUnavailable, import_vault
from .base import ImportedItem, Importer, ImporterError, ImportOptions

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 20000
COLUMNS = ("title", "status", "type", "base_game", "store_url", "platform")
ALIASES = {
    "name": "title",
    "game": "title",
    "game title": "title",
    "kind": "type",
    "dlc_of": "base_game",
    "base game": "base_game",
    "parent": "base_game",
    "url": "store_url",
    "store url": "store_url",
    "link": "store_url",
    "format": "platform",
    "system": "platform",
}
TEMPLATE_CSV = (
    "title,status,type,base_game,store_url,platform\n"
    "Starfall Drift,owned,game,,,\n"
    "Starfall Drift: Deep Orbit,owned,dlc,Starfall Drift,,\n"
    "Ashen Choir,wishlist,game,,,\n"
)


class ListError(ValueError):
    """The uploaded file could not be read. The message says why, in plain words."""


def _clean_url(value: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc or len(value) > 500:
        return None
    return value


def _row(raw: dict[str, Any], n: int) -> dict[str, str] | None:
    row = {}
    for k, v in raw.items():
        if k is None:
            continue
        key = str(k).strip().lower().lstrip("\ufeff")
        key = ALIASES.get(key, key)
        if key in COLUMNS and v is not None:
            row[key] = str(v).strip()
    title = row.get("title", "")[:200]
    if not title:
        return None
    status = row.get("status", "").lower() or "owned"
    if status in {"wish", "wishlisted"}:
        status = "wishlist"
    if status not in {"owned", "wishlist"}:
        raise ListError(f"Row {n}: status must be owned or wishlist, not “{row.get('status')}”.")
    kind = row.get("type", "").lower() or "game"
    if kind in {"addon", "add-on", "expansion"}:
        kind = "dlc"
    if kind not in {"game", "dlc"}:
        raise ListError(f"Row {n}: type must be game or dlc, not “{row.get('type')}”.")
    return {
        "title": title,
        "status": status,
        "type": kind,
        "base_game": row.get("base_game", "")[:200],
        "store_url": _clean_url(row.get("store_url", "")) or "",
        "platform": row.get("platform", "")[:60],
    }


def parse_list(data: bytes, filename: str = "") -> list[dict[str, str]]:
    """Read an uploaded CSV or JSON list into uniform rows."""
    if len(data) > MAX_BYTES:
        raise ListError("That file is larger than 2 MB. Split it or remove columns you don't need.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            raise ListError("The file is not text. Save it as CSV (UTF-8) or JSON and try again.") from None
    stripped = text.lstrip()
    if not stripped:
        raise ListError("The file is empty.")
    raw_rows: list[dict[str, Any]]
    if filename.lower().endswith(".json") or stripped[0] in "[{":
        try:
            body = json.loads(stripped)
        except ValueError:
            raise ListError("The JSON in that file could not be read. Check it is valid JSON.") from None
        if isinstance(body, dict):
            body = body.get("games", body.get("items"))
        if not isinstance(body, list):
            raise ListError("The JSON must be a list of games, or an object with a “games” list.")
        raw_rows = []
        for entry in body:
            if isinstance(entry, str):
                raw_rows.append({"title": entry})
            elif isinstance(entry, dict):
                raw_rows.append(entry)
    else:
        try:
            dialect = csv.Sniffer().sniff(stripped[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = list(csv.reader(io.StringIO(stripped), dialect))
        if not reader:
            raise ListError("The file has no rows.")
        header = [ALIASES.get(h.strip().lower(), h.strip().lower()) for h in reader[0]]
        if "title" in header:
            raw_rows = [dict(zip(header, r, strict=False)) for r in reader[1:]]
        else:
            raw_rows = [{"title": r[0]} for r in reader if r]
    if len(raw_rows) > MAX_ROWS:
        raise ListError(f"That file has more than {MAX_ROWS} rows.")
    rows = [r for n, raw in enumerate(raw_rows, 2) if (r := _row(raw, n))]
    if not rows:
        raise ListError("No games found. The file needs a “title” column (or titles in the first column).")
    return rows


class FileImporter(Importer):
    """A source whose games come from a list uploaded in Settings."""

    setup = "file"
    store_search: ClassVar[str | None] = None  # e.g. "https://store.example/search?{query}"
    search_param: ClassVar[str] = "q"
    how_to_list: ClassVar[tuple[str, ...]] = ()

    @property
    def vault(self):
        return import_vault(self.config.data_dir)

    def is_configured(self) -> bool:
        return self.vault.has(self.key)

    def missing(self) -> list[str]:
        return [] if self.is_configured() else ["an uploaded list"]

    def stored(self) -> dict[str, Any] | None:
        return self.vault.get(self.key)

    def save(self, rows: list[dict[str, str]], filename: str) -> None:
        try:
            self.vault.put(
                self.key,
                {
                    "uploaded_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M"),
                    "file_type": "JSON" if filename.lower().endswith(".json") else "CSV",
                    "rows": rows,
                },
            )
        except StorageUnavailable as exc:
            raise ImporterError(str(exc)) from None
        except OSError:
            raise ImporterError("The list could not be saved in the data folder.") from None

    def remove(self) -> bool:
        return self.vault.delete(self.key)

    def link_for(self, title: str, url: str) -> str | None:
        if url:
            return url
        if self.store_search:
            return self.store_search.format(query=urlencode({self.search_param: title}))
        return None

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        doc = self.stored()
        if doc is None:
            # No list (or it was removed): nothing from this source, so a sync
            # clears what an earlier upload added. Hand-added games stay.
            return []
        rows = doc.get("rows") or []
        items = []
        game_ids = {
            strict_key(r["title"]): f"list:{strict_key(r['title'])}" for r in rows if r["type"] == "game"
        }
        for r in rows:
            key = strict_key(r["title"])
            if (r["status"] == "wishlist" and not options.wishlist) or (
                r["type"] == "dlc" and not options.dlc
            ):
                continue
            if r["type"] == "dlc":
                parent_key = strict_key(r["base_game"]) if r.get("base_game") else ""
                items.append(
                    ImportedItem(
                        external_id=f"list-dlc:{key}",
                        title=r["title"],
                        status=r["status"],
                        kind="dlc",
                        parent_external_id=game_ids.get(parent_key),
                        parent_title=r.get("base_game") or None,
                        store_url=self.link_for(r["title"], r.get("store_url", "")),
                        platform=r.get("platform") or None,
                    )
                )
            else:
                items.append(
                    ImportedItem(
                        external_id=f"list:{key}",
                        title=r["title"],
                        status=r["status"],
                        store_url=self.link_for(r["title"], r.get("store_url", "")),
                        platform=r.get("platform") or None,
                    )
                )
        return items

    def test(self) -> str:
        doc = self.stored()
        if doc is None:
            raise ImporterError("No list uploaded yet.")
        return f"List from {doc.get('uploaded_at')} UTC with {len(doc.get('rows') or [])} games is ready."


class UbisoftImporter(FileImporter):
    key = "ubi"
    label = "Ubisoft Connect"
    group = "pc"
    short = "UBI"
    color = "#5AA7FF"
    method = "A CSV or JSON list you upload in Settings. Ubisoft has no public library API."
    supports_wishlist = True
    supports_dlc = True
    store_search = "https://store.ubisoft.com/search?{query}"
    how_to_list = (
        "Ubisoft Connect can't export a list. In the Ubisoft Connect app or at ubisoft.com, open Games, "
        "and type the titles into a spreadsheet with a “title” column (add status for wishlist games).",
        "Save it as CSV and upload it here. Upload again whenever you buy something; the new list "
        "replaces the old one.",
    )


class EAImporter(FileImporter):
    key = "ea"
    label = "EA app"
    group = "pc"
    short = "EA"
    color = "#FF7A66"
    method = "A CSV or JSON list you upload in Settings. EA has no public library API."
    supports_wishlist = True
    supports_dlc = True
    how_to_list = (
        "The EA app can't export a list. Open the EA app's Library, and type the titles into a "
        "spreadsheet with a “title” column (add status for wishlist games).",
        "Save it as CSV and upload it here. Upload again whenever you buy something; the new list "
        "replaces the old one.",
    )


class SwitchImporter(FileImporter):
    key = "switch"
    label = "Nintendo Switch"
    group = "console"
    short = "NSW"
    color = "#E8505B"
    method = (
        "Add games by hand on the Sync page, or upload a CSV or JSON list here. To import automatically, "
        "connect the Nintendo Account source instead (unofficial)."
    )
    supports_wishlist = True
    supports_dlc = True
    unconfigured_status = "manual"
    how_to_list = (
        "Add a few games at a time with “Add a game by hand” on the Sync page.",
        "Or, for a whole shelf, upload a CSV with a “title” column (and platform, such as Cartridge "
        "or Digital). Uploading again replaces the uploaded list; games added by hand are kept.",
    )
