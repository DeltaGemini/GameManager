"""Configuration read from the environment.

Connector values (API keys, account IDs, addresses) come from two places:
the Settings page, which keeps them in ``<data dir>/settings/connectors.json``
in the server's data volume (owner-only), and environment variables from the
server's env file. A value saved in Settings wins; clearing it there falls back
to the environment. Neither is ever committed, written to the library
database or rendered in a page.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field

from .vault import JsonVault, lock_for

DEFAULT_ALLOWED_NETWORKS = "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,::1/128,fc00::/7,fe80::/10"


@dataclass(frozen=True)
class Config:
    db_path: str = "/data/gamemanager.db"
    listen_host: str = "0.0.0.0"  # noqa: S104 - inside the container; compose binds the host side to the LAN
    listen_port: int = 8080
    allowed_networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = field(default_factory=tuple)
    scheduler_enabled: bool = True
    env: dict[str, str] = field(default_factory=dict)
    # Where login tokens and uploaded game lists are kept: the data volume.
    # Empty (an in-memory database with no GM_DATA_DIR) means nothing is stored.
    data_dir: str = ""

    # --------------------------------------------------- connector values
    def _store(self):
        return JsonVault(self.data_dir, "settings")

    @property
    def can_store(self) -> bool:
        return bool(self.data_dir)

    def stored_values(self) -> dict[str, str]:
        if not self.data_dir:
            return {}
        doc = self._store().get(CONNECTORS_FILE) or {}
        return {k: v for k, v in doc.items() if isinstance(k, str) and isinstance(v, str) and v.strip()}

    def save_values(self, changes: dict[str, str | None]) -> None:
        """Save values entered in Settings. ``None`` or blank clears one (back to the env file)."""
        store = self._store()
        with lock_for_settings():
            doc = self.stored_values()
            for name, value in changes.items():
                if value is None or not value.strip():
                    doc.pop(name, None)
                else:
                    doc[name] = value.strip()
            if doc:
                store.put(CONNECTORS_FILE, doc)
            else:
                store.delete(CONNECTORS_FILE)

    def source(self, name: str) -> str | None:
        """Where a value comes from: 'settings', 'env' or None. Never the value itself."""
        if name in self.stored_values():
            return "settings"
        if _clean(self.env.get(name, "")):
            return "env"
        return None

    def secret(self, name: str) -> str:
        """Return a value for use by an importer. Never render this."""
        stored = self.stored_values().get(name)
        if stored:
            return _clean(stored)
        return _clean(self.env.get(name, ""))

    def has(self, name: str) -> bool:
        return bool(self.secret(name))


CONNECTORS_FILE = "connectors"


def lock_for_settings():
    return lock_for("settings/" + CONNECTORS_FILE)


def _clean(value: str) -> str:
    value = value.strip()
    # Values pasted with quotes around them (KEY="value") keep the quotes in some env editors.
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def parse_networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return tuple(nets)


def default_data_dir(db_path: str) -> str:
    if db_path == ":memory:":
        return ""
    return os.path.dirname(os.path.abspath(db_path))


def load_config(environ: dict[str, str] | None = None) -> Config:
    env = dict(os.environ if environ is None else environ)
    db_path = env.get("GM_DB_PATH", "/data/gamemanager.db")
    return Config(
        db_path=db_path,
        data_dir=env.get("GM_DATA_DIR", "").strip() or default_data_dir(db_path),
        listen_host=env.get("GM_LISTEN_HOST", "0.0.0.0"),  # noqa: S104
        listen_port=int(env.get("GM_LISTEN_PORT", "8080")),
        allowed_networks=parse_networks(env.get("GM_ALLOWED_NETWORKS", DEFAULT_ALLOWED_NETWORKS)),
        scheduler_enabled=env.get("GM_SCHEDULER", "on").lower() not in {"0", "off", "false", "no"},
        env=env,
    )
