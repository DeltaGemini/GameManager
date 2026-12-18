"""Login tokens and uploaded game lists, kept in the data volume on the server.

Store logins (Epic, GOG) hand back tokens after a one-time sign-in. They are
written as small JSON files under ``<data dir>/tokens`` with owner-only
permissions, never to the library database, never to the code repository and
never to the logs. Pages only ever learn whether a token is there.

Uploaded lists (Ubisoft Connect, EA app, Switch) go under ``<data dir>/imports``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

_KEY = re.compile(r"^[a-z0-9_-]{1,32}$")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class StorageUnavailable(Exception):
    """No data directory is configured, so nothing can be stored."""


def lock_for(name: str) -> threading.Lock:
    """One lock per stored file, so a sync and a test can't both refresh a token."""
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


class JsonVault:
    """A folder of small JSON documents, readable by the app's user only."""

    def __init__(self, data_dir: str, folder: str):
        self.root = Path(data_dir) / folder if data_dir else None

    @property
    def available(self) -> bool:
        return self.root is not None

    def _path(self, key: str) -> Path:
        if self.root is None:
            raise StorageUnavailable("No data folder is set, so GameManager can't store this.")
        if not _KEY.match(key):
            raise ValueError("bad key")
        return self.root / f"{key}.json"

    def has(self, key: str) -> bool:
        return self.root is not None and self._path(key).is_file()

    def get(self, key: str) -> dict[str, Any] | None:
        if self.root is None:
            return None
        path = self._path(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def put(self, key: str, data: dict[str, Any]) -> None:
        path = self._path(key)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{key}.", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def delete(self, key: str) -> bool:
        if self.root is None:
            return False
        try:
            self._path(key).unlink()
            return True
        except FileNotFoundError:
            return False


def token_vault(data_dir: str) -> JsonVault:
    return JsonVault(data_dir, "tokens")


def import_vault(data_dir: str) -> JsonVault:
    return JsonVault(data_dir, "imports")
