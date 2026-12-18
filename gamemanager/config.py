"""Configuration read from the environment.

Secrets (API keys, tokens, account IDs) are only ever read from environment
variables, which come from an env file that lives on the server and is never
committed. They are never written to the database and never rendered in a page.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field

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

    def secret(self, name: str) -> str:
        """Return a secret value for use by an importer. Never render this."""
        value = self.env.get(name, "").strip()
        # Values pasted with quotes around them (KEY="value") keep the quotes in some env editors.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1].strip()
        return value

    def has(self, name: str) -> bool:
        return bool(self.secret(name))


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
