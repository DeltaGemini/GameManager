"""The importer plug-in interface.

An importer turns one source (a store, a console account, RetroManager) into a
list of ImportedItem. It never writes to the database itself; sync.py does
that, so every importer gets the same matching, merging and removal rules.

To add a source in a later phase, subclass Importer, give it a unique ``key``
and register it in ``gamemanager/importers/__init__.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import ClassVar

import httpx

from ..config import Config


class ImporterError(Exception):
    """A sync failed. ``auth`` marks a rejected or expired credential."""

    def __init__(self, message: str, *, auth: bool = False):
        super().__init__(message)
        self.auth = auth


@dataclass
class ImportedItem:
    external_id: str
    title: str
    status: str = "owned"  # 'owned' or 'wishlist'
    kind: str = "game"  # 'game' or 'dlc'
    parent_external_id: str | None = None  # for DLC: the base game's id in the same source
    parent_title: str | None = None  # for DLC: the base game's title, if its id is not known
    store_url: str | None = None
    platform: str | None = None  # e.g. a console or retro system name
    year: int | None = None
    genre: str | None = None
    developer: str | None = None
    description: str | None = None
    # Pictures the source offers for it, {kind: url}: cover, hero, logo, header,
    # screenshot_<n>. Downloaded later by gamemanager/art, never hotlinked.
    images: dict[str, str] = field(default_factory=dict)
    # Time played, where the source reports it (Steam, PlayStation). None = not known.
    playtime_minutes: int | None = None
    last_played: str | None = None  # UTC "YYYY-MM-DD HH:MM:SS"


@dataclass(frozen=True)
class Credential:
    label: str
    env: str
    optional: bool = False
    # How it is entered in Settings: 'secret' (a key or ID, typed into a hidden
    # field), 'pin' (4 to 8 digits, typed into a hidden field), 'url' (an http(s)
    # address), 'text' or 'path' (a file on the server).
    kind: str = "secret"
    hint: str = ""


@dataclass(frozen=True)
class ExtraOption:
    """An on/off choice of one importer's own, shown under "What to import"."""

    name: str
    label: str
    hint: str
    default: bool = False


@dataclass
class ImportOptions:
    wishlist: bool = True
    dlc: bool = True
    # The importer's own choices (see Importer.extra_options), by name.
    extras: dict[str, bool] = field(default_factory=dict)


class Importer:
    key: ClassVar[str]
    label: ClassVar[str]
    group: ClassVar[str]  # 'pc', 'console', 'retro'
    short: ClassVar[str]
    color: ClassVar[str]
    method: ClassVar[str]
    credentials: ClassVar[tuple[Credential, ...]] = ()
    supports_wishlist: ClassVar[bool] = False
    supports_dlc: ClassVar[bool] = False
    # How it is set up: 'env' (values entered in Settings or the env file), 'login' (a
    # one-time sign-in from Settings) or 'file' (a list uploaded in Settings).
    setup: ClassVar[str] = "env"
    # Status shown while it is not set up: 'setup' (needs setup) or 'manual'.
    unconfigured_status: ClassVar[str] = "setup"
    # Plain-language notes shown in Settings (what is unofficial, what may break).
    notes: ClassVar[tuple[str, ...]] = ()
    # Its own on/off choices, kept with the wishlist and DLC choices.
    extra_options: ClassVar[tuple[ExtraOption, ...]] = ()

    def __init__(self, config: Config, client: httpx.Client | Callable[[], httpx.Client] | None = None):
        # A client, or a function that makes one. Pages build importers just to
        # ask whether they are set up, so the client is only made when needed:
        # making one loads the certificate store, which is slow.
        self.config = config
        self._http = client if isinstance(client, httpx.Client) else None
        self._make_http = client if callable(client) and self._http is None else None

    @property
    def client(self) -> httpx.Client:
        if self._http is None:
            make = self._make_http or (lambda: httpx.Client(timeout=30.0, follow_redirects=False))
            self._http = make()
        return self._http

    @client.setter
    def client(self, value: httpx.Client) -> None:
        self._http = value

    def is_configured(self) -> bool:
        return all(self.config.has(c.env) for c in self.credentials if not c.optional)

    def missing(self) -> list[str]:
        return [c.env for c in self.credentials if not c.optional and not self.config.has(c.env)]

    def test(self) -> str:
        """Check that the credentials work. Return a short, value-free message."""
        items = self.fetch(ImportOptions(wishlist=False, dlc=False))
        return f"Connection works. {len(items)} games visible."

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        raise NotImplementedError


@dataclass(frozen=True)
class PlannedIntegration:
    """An integration shown in Settings but not built yet."""

    key: str
    label: str
    group: str
    short: str
    color: str
    method: str
    phase: str = "Later phase"
    notes: list[str] = field(default_factory=list)
