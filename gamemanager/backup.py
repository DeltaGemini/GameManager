"""Backing up GameManager and putting a backup back.

A backup is one zip file:

- ``manifest.json``   what is in it, the GameManager version and when it was made
- ``gamemanager.db``  a consistent copy of the library database: games, store
                      entries, wishlists, duplicates decisions, pictures chosen by
                      hand, kept prices and every non-secret setting
- ``imports/*.json``  game lists uploaded for Ubisoft, EA and Switch
- ``media/...``       the pictures, only when asked for (they can be large and are
                      fetched again by themselves otherwise)
- ``secrets.enc``     keys, addresses and store logins saved in Settings, only when
                      a passphrase is given; encrypted with AES-256-GCM using a key
                      made from the passphrase with scrypt

Without a passphrase nothing secret is written to the file. Values in the
server's env file are never included: they stay in the env file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .config import CONNECTORS_FILE, Config, lock_for_settings
from .db import Database
from .vault import JsonVault, import_vault, token_vault

FORMAT = 1
DB_NAME = "gamemanager.db"
MANIFEST = "manifest.json"
SECRETS = "secrets.enc"
MIN_PASSPHRASE = 10
KEEP_SAFETY_COPIES = 3
MAX_TOTAL = 20 * 1024**3  # 20 GB unpacked, pictures included
MAX_SMALL = 64 * 1024**2  # manifest, secrets and each list
_MEMBER = re.compile(
    r"^(manifest\.json|gamemanager\.db|secrets\.enc|imports/[a-z0-9_-]{1,32}\.json"
    r"|media/[0-9]{1,12}/[a-z]+(-[0-9]{1,2})?(-thumb)?\.webp)$"
)
# scrypt cost: 2^15 x 8 x 128 bytes = 32 MB of memory, well under a second.
_SCRYPT = {"n": 2**15, "r": 8, "p": 1}


class BackupError(Exception):
    """A backup can't be made or put back. The message is safe to show."""


@dataclass
class Contents:
    games: int = 0
    lists: int = 0
    pictures: int = 0
    secrets: bool = False
    created: str = ""
    version: str = ""
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ crypto
def _key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, maxmem=64 * 1024**2, dklen=32, **_SCRYPT)


def encrypt(data: bytes, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = {
        "v": 1,
        "kdf": "scrypt",
        **_SCRYPT,
        "salt": base64.b64encode(salt).decode(),
        "alg": "AES-256-GCM",
    }
    head = json.dumps(header, sort_keys=True).encode()
    box = AESGCM(_key(passphrase, salt)).encrypt(nonce, data, head)
    return json.dumps(
        {"header": header, "nonce": base64.b64encode(nonce).decode(), "data": base64.b64encode(box).decode()}
    ).encode()


def decrypt(blob: bytes, passphrase: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        doc = json.loads(blob)
        header = doc["header"]
        if header.get("v") != 1 or header.get("kdf") != "scrypt" or header.get("alg") != "AES-256-GCM":
            raise ValueError
        if (header["n"], header["r"], header["p"]) != (_SCRYPT["n"], _SCRYPT["r"], _SCRYPT["p"]):
            raise ValueError
        salt = base64.b64decode(header["salt"])
        nonce = base64.b64decode(doc["nonce"])
        box = base64.b64decode(doc["data"])
    except (ValueError, KeyError, TypeError):
        raise BackupError("The keys and logins in this backup can't be read: the file is damaged.") from None
    head = json.dumps(header, sort_keys=True).encode()
    try:
        return AESGCM(_key(passphrase, salt)).decrypt(nonce, box, head)
    except InvalidTag:
        raise BackupError(
            "Wrong passphrase for this backup's keys and logins. Nothing was changed."
        ) from None


# ------------------------------------------------------------------ helpers
def _vault_docs(vault: JsonVault) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if vault.root is None or not vault.root.is_dir():
        return out
    for path in sorted(vault.root.glob("*.json")):
        doc = vault.get(path.stem) if re.fullmatch(r"[a-z0-9_-]{1,32}", path.stem) else None
        if doc is not None:
            out[path.stem] = doc
    return out


def _private_tempfile(directory: Path | None, suffix: str) -> Path:
    if directory is not None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=directory, prefix=".gm-", suffix=suffix)
    os.fchmod(fd, 0o600)
    os.close(fd)
    return Path(name)


def _snapshot(db: Database, target: Path) -> None:
    """A consistent copy of the live database, even while a sync writes to it."""
    dest = sqlite3.connect(target)
    try:
        with db._lock:
            db._conn.backup(dest)
    finally:
        dest.close()


class BackupService:
    def __init__(self, config: Config, db: Database, art_store=None):
        self.config = config
        self.db = db
        self.art_store = art_store
        self.root = Path(config.data_dir) / "backups" if config.data_dir else None

    # ---------------------------------------------------------------- make
    def summary(self) -> dict:
        """What a backup would hold, for the Settings page. Never any values."""
        games = self.db.one("SELECT COUNT(*) AS n FROM games")
        pics = self.db.one("SELECT COUNT(*) AS n, COALESCE(SUM(bytes), 0) AS b FROM art")
        stored = self.config.stored_values()
        logins = _vault_docs(token_vault(self.config.data_dir)) if self.config.data_dir else {}
        return {
            "games": games["n"] if games else 0,
            "lists": len(_vault_docs(import_vault(self.config.data_dir))) if self.config.data_dir else 0,
            "pictures": pics["n"] if pics else 0,
            "pictures_mb": round((pics["b"] if pics else 0) / 1_000_000, 1),
            "saved_values": len(stored),
            "logins": len(logins),
            "safety_copies": [p.name for p in self.safety_copies()],
        }

    def create(self, passphrase: str = "", pictures: bool = False) -> tuple[Path, str]:
        """Write a backup zip to a private temporary file. Returns (path, download name).
        The caller deletes the file once it is sent."""
        passphrase = passphrase or ""
        if passphrase and len(passphrase) < MIN_PASSPHRASE:
            raise BackupError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters, or none.")
        tmp_dir = self.root / ".tmp" if self.root else None
        out = _private_tempfile(tmp_dir, ".zip")
        db_copy = _private_tempfile(tmp_dir, ".db")
        try:
            _snapshot(self.db, db_copy)
            contains = ["library", "settings"]
            lists = _vault_docs(import_vault(self.config.data_dir)) if self.config.data_dir else {}
            with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(db_copy, DB_NAME)
                for key, doc in lists.items():
                    zf.writestr(f"imports/{key}.json", json.dumps(doc))
                if lists:
                    contains.append("lists")
                if passphrase:
                    zf.writestr(SECRETS, encrypt(json.dumps(self._secrets()).encode(), passphrase))
                    contains.append("keys and logins")
                if pictures and self.art_store is not None and self.art_store.root is not None:
                    root = self.art_store.root
                    n = 0
                    for f in sorted(root.glob("[0-9]*/*.webp")):
                        rel = f"media/{f.relative_to(root).as_posix()}"
                        if _MEMBER.match(rel):
                            # Pictures are already compressed; storing them is faster.
                            zf.write(f, rel, compress_type=zipfile.ZIP_STORED)
                            n += 1
                    if n:
                        contains.append("pictures")
                zf.writestr(
                    MANIFEST,
                    json.dumps(
                        {
                            "app": "GameManager",
                            "format": FORMAT,
                            "version": __version__,
                            "created": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "contains": contains,
                        },
                        indent=2,
                    ),
                )
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        finally:
            db_copy.unlink(missing_ok=True)
        name = "gamemanager-backup-" + datetime.now(UTC).strftime("%Y%m%d-%H%M") + ".zip"
        return out, name

    def _secrets(self) -> dict:
        return {
            "settings": self.config.stored_values(),
            "tokens": _vault_docs(token_vault(self.config.data_dir)) if self.config.data_dir else {},
        }

    def upload_target(self) -> Path:
        """A private temporary file for an uploaded backup, in the data volume."""
        return _private_tempfile(self.root / ".tmp" if self.root else None, ".zip")

    # ---------------------------------------------------------------- read
    def inspect(self, path: Path) -> tuple[zipfile.ZipFile, dict]:
        """Open and check an uploaded backup. Raises BackupError if it isn't one."""
        try:
            zf = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError):
            raise BackupError("That file isn't a GameManager backup (not a zip file).") from None
        try:
            infos = zf.infolist()
            names = [i.filename for i in infos]
            if MANIFEST not in names or DB_NAME not in names:
                raise BackupError("That file isn't a GameManager backup (no library in it).")
            if len(set(names)) != len(names):
                raise BackupError("That backup has the same file in it twice, so it isn't used.")
            total = 0
            for info in infos:
                if not _MEMBER.match(info.filename) or info.is_dir():
                    raise BackupError("That backup has unexpected files in it, so it isn't used.")
                if info.filename not in (DB_NAME,) and not info.filename.startswith("media/"):
                    if info.file_size > MAX_SMALL:
                        raise BackupError("That backup has a file that is far too big, so it isn't used.")
                total += info.file_size
            if total > MAX_TOTAL:
                raise BackupError("That backup is too big to unpack.")
            try:
                manifest = json.loads(zf.read(MANIFEST))
            except ValueError:
                raise BackupError("That backup's description is damaged.") from None
            if not isinstance(manifest, dict) or manifest.get("app") != "GameManager":
                raise BackupError("That file isn't a GameManager backup.")
            if not isinstance(manifest.get("format"), int) or manifest["format"] > FORMAT:
                raise BackupError(
                    "That backup was made by a newer GameManager. Update GameManager, then restore it."
                )
            return zf, manifest
        except BaseException:
            zf.close()
            raise

    # ---------------------------------------------------------------- restore
    def restore(self, path: Path, passphrase: str = "") -> Contents:
        """Put a backup back. Everything is checked first; if anything is wrong,
        nothing is changed. A copy of the current database is kept first."""
        tmp_dir = self.root / ".tmp" if self.root else None
        zf, manifest = self.inspect(path)
        db_file = _private_tempfile(tmp_dir, ".db")
        try:
            with zf.open(DB_NAME) as src, open(db_file, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            games = _check_database(db_file)

            secret_doc = None
            names = set(zf.namelist())
            notes: list[str] = []
            if SECRETS in names:
                if passphrase:
                    raw = decrypt(zf.read(SECRETS), passphrase)
                    try:
                        secret_doc = json.loads(raw)
                    except ValueError:
                        raise BackupError("The keys and logins in this backup are damaged.") from None
                    if not isinstance(secret_doc, dict):
                        raise BackupError("The keys and logins in this backup are damaged.")
                else:
                    notes.append(
                        "The backup has keys and logins in it, but no passphrase was given, so they were "
                        "left as they are on this server."
                    )
            lists = {}
            for name in sorted(n for n in names if n.startswith("imports/")):
                try:
                    doc = json.loads(zf.read(name))
                except ValueError:
                    raise BackupError("A game list in that backup is damaged.") from None
                if isinstance(doc, dict):
                    lists[name[len("imports/") : -len(".json")]] = doc

            # Every check passed: now change things.
            self.keep_safety_copy()
            src = sqlite3.connect(db_file)
            try:
                with self.db._lock:
                    src.backup(self.db._conn)
            finally:
                src.close()
            self.db._migrate()

            if self.config.data_dir:
                vault = import_vault(self.config.data_dir)
                for key in _vault_docs(vault):
                    if key not in lists:
                        vault.delete(key)
                for key, doc in lists.items():
                    vault.put(key, doc)

            if secret_doc is not None:
                self._put_secrets(secret_doc)

            media = sorted(n for n in names if n.startswith("media/"))
            pictures = self._put_pictures(zf, media)
            if not media:
                notes.append(
                    "Pictures weren't in the backup; any that are missing are fetched again by themselves."
                )
            return Contents(
                games=games,
                lists=len(lists),
                pictures=pictures,
                secrets=secret_doc is not None,
                created=str(manifest.get("created", ""))[:32],
                version=str(manifest.get("version", ""))[:16],
                notes=notes,
            )
        finally:
            zf.close()
            db_file.unlink(missing_ok=True)

    def _put_secrets(self, doc: dict) -> None:
        if not self.config.data_dir:
            return
        values = doc.get("settings") or {}
        if isinstance(values, dict):
            clean = {
                k: v for k, v in values.items() if isinstance(k, str) and isinstance(v, str) and v.strip()
            }
            store = JsonVault(self.config.data_dir, "settings")
            with lock_for_settings():
                if clean:
                    store.put(CONNECTORS_FILE, clean)
                else:
                    store.delete(CONNECTORS_FILE)
        tokens = doc.get("tokens") or {}
        if isinstance(tokens, dict):
            vault = token_vault(self.config.data_dir)
            for key, tok in tokens.items():
                if isinstance(tok, dict) and re.fullmatch(r"[a-z0-9_-]{1,32}", str(key)):
                    vault.put(key, tok)

    def _put_pictures(self, zf: zipfile.ZipFile, media: list[str]) -> int:
        store = self.art_store
        if store is None or store.root is None:
            return 0
        if media:
            if store.root.is_dir():
                shutil.rmtree(store.root, ignore_errors=True)
            for name in media:
                target = store.root / name[len("media/") :]
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
        # Keep only the pictures whose file is really there (and is the same
        # size the database says), so a restore on another server, or an older
        # backup, fetches the rest again instead of showing nothing or the wrong
        # game's picture.
        dropped: set[int] = set()
        for r in self.db.query("SELECT game_id, kind, n, file, bytes FROM art"):
            f = store.root / r["file"]
            ok = f.is_file() and (r["bytes"] is None or f.stat().st_size == r["bytes"])
            if not ok:
                self.db.execute(
                    "DELETE FROM art WHERE game_id = ? AND kind = ? AND n = ?",
                    (r["game_id"], r["kind"], r["n"]),
                )
                dropped.add(r["game_id"])
        for gid in dropped:
            self.db.execute("UPDATE games SET art_checked_at = NULL WHERE id = ?", (gid,))
        store.prune()
        row = self.db.one("SELECT COUNT(*) AS n FROM art")
        return row["n"] if row else 0

    # ---------------------------------------------------------- safety copies
    def safety_copies(self) -> list[Path]:
        if self.root is None or not self.root.is_dir():
            return []
        return sorted(self.root.glob("before-restore-*.db"), reverse=True)

    def keep_safety_copy(self) -> Path | None:
        """A copy of the database as it was before a restore, in <data>/backups.
        The newest three are kept."""
        if self.root is None:
            return None
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = self.root / ("before-restore-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + ".db")
        tmp = _private_tempfile(self.root, ".db")
        _snapshot(self.db, tmp)
        os.replace(tmp, target)
        for old in self.safety_copies()[KEEP_SAFETY_COPIES:]:
            old.unlink(missing_ok=True)
        return target

    def cleanup(self) -> None:
        """Remove temporary files left by a backup or restore that was cut short."""
        if self.root is not None and (self.root / ".tmp").is_dir():
            shutil.rmtree(self.root / ".tmp", ignore_errors=True)


def _check_database(path: Path) -> int:
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        raise BackupError("The library in that backup can't be opened.") from None
    try:
        ok = con.execute("PRAGMA quick_check").fetchone()
        if not ok or ok[0] != "ok":
            raise BackupError("The library in that backup is damaged, so it wasn't used.")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"games", "entries", "settings"} <= tables:
            raise BackupError("That backup has no GameManager library in it.")
        return con.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    except sqlite3.DatabaseError:
        raise BackupError("The library in that backup can't be read.") from None
    finally:
        con.close()
