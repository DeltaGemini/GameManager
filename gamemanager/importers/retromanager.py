"""RetroManager importer (read only).

Uses RetroManager's own REST API on the home network:

* ``GET /api/systems`` lists the EmulationStation systems, with a full name and
  a game count for each;
* ``GET /api/systems/<system>/games`` lists one system's gamelist entries
  (``path``, ``name``, ``releasedate``, ``developer``, ``genre``, ``desc``,
  ``rom_exists``...).

Only entries whose ROM file exists are imported. Each game links back to
RetroManager's own page for it: ``<base>/?system=<system>&game=<rom path>``.

If RetroManager has login switched on, set RETROMANAGER_PROFILE to a profile
name. A player profile signs in without a PIN; a profile that asks for a PIN
(an admin) also needs RETROMANAGER_PIN. GameManager signs in as that profile
and only ever reads.

As a fallback, RETROMANAGER_EXPORT_FILE can point at a JSON file of games
mounted into the container (see ``parse_export``).
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx

from ..art.sources import retro_images
from .base import Credential, ImportedItem, Importer, ImporterError, ImportOptions

LOGIN_COOKIE = "rm_profile"
ADDRESS_HELP = (
    "Set the RetroManager address (RETROMANAGER_URL) to RetroManager's own address and port "
    "only, with nothing after it, for example http://<server-address>:5000."
)


def base_address(raw: str) -> str:
    """RetroManager's root address: scheme, host and port only. A pasted page
    address such as http://host:5000/shelf would otherwise put the API calls
    under that page and get its HTML back."""
    value = raw.strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    parts = urlsplit(value)
    if not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


# EmulationStation system ids whose usual short name differs from the id upper-cased.
SYSTEM_SHORT = {
    "megadrive": "MD",
    "genesis": "MD",
    "mastersystem": "SMS",
    "gamegear": "GG",
    "pcengine": "PCE",
    "tg16": "PCE",
    "psx": "PSX",
    "atari2600": "A2600",
    "atari7800": "A7800",
    "atarilynx": "LYNX",
    "neogeo": "NEO GEO",
    "virtualboy": "VB",
    "wonderswan": "WS",
    "wonderswancolor": "WSC",
    "gameandwatch": "G&W",
    "famicom": "NES",
    "sfc": "SNES",
    "segacd": "MCD",
    "sega32x": "32X",
    "dreamcast": "DC",
    "gamecube": "GC",
    "ngc": "GC",
    "psvita": "VITA",
}


def system_short(system_id: str) -> str:
    """A short, upper-case name for a RetroManager system id (gba -> GBA, megadrive -> MD).
    RetroManager's API only gives the id and a full name, so unknown ids are just upper-cased."""
    key = (system_id or "").strip().lower()
    return SYSTEM_SHORT.get(key) or key.upper()


def entry_system(external_id: str) -> str:
    """The system id in a RetroManager entry's external id (``gba/Some Game.gba``), or ""."""
    head, sep, _ = (external_id or "").partition("/")
    return head if sep else ""


def redirected(status: int) -> ImporterError:
    return ImporterError(
        f"That address redirects elsewhere (HTTP {status}). Check http versus https and the port. {ADDRESS_HELP}"
    )


def not_retromanager(resp: httpx.Response) -> ImporterError:
    kind = resp.headers.get("content-type", "").split(";")[0].strip() or "unknown content"
    if "html" in kind:
        return ImporterError(f"That address answered with a web page, not RetroManager's API. {ADDRESS_HELP}")
    return ImporterError(f"That address answered with {kind}, not RetroManager's API. {ADDRESS_HELP}")


def _year(value: Any) -> int | None:
    """RetroManager keeps EmulationStation dates such as 19940101T000000."""
    if value is None:
        return None
    m = re.search(r"(19|20)\d{2}", str(value))
    return int(m.group(0)) if m else None


def game_link(base: str, system: str, rom_path: str) -> str:
    return f"{base.rstrip('/')}/?{urlencode({'system': system, 'game': rom_path}, quote_via=quote)}"


def to_items(base: str, system: str, system_label: str, games: list[dict]) -> list[ImportedItem]:
    items = []
    for g in games:
        path, name = g.get("path"), g.get("name")
        if not path or not name or g.get("rom_exists") is False:
            continue
        items.append(
            ImportedItem(
                external_id=f"{system}/{str(path).removeprefix('./')}",
                title=str(name),
                platform=system_label,
                year=_year(g.get("releasedate")),
                genre=g.get("genre") or None,
                developer=g.get("developer") or None,
                description=g.get("desc") or None,
                store_url=game_link(base, system, str(path)) if base else None,
                images=retro_images(g),
            )
        )
    return items


def parse_export(data: Any) -> list[ImportedItem]:
    """A JSON export: a list of games, or {"games": [...]}. Each game has
    ``system``, ``path`` (or ``id``) and ``name`` (or ``title``)."""
    if isinstance(data, dict) and isinstance(data.get("games"), list):
        data = data["games"]
    if not isinstance(data, list):
        raise ImporterError("The RetroManager export is not a list of games.")
    items = []
    for g in data:
        if not isinstance(g, dict):
            continue
        system = str(g.get("system") or "")
        name = g.get("name") or g.get("title")
        path = g.get("path") or g.get("id") or name
        if not name or g.get("rom_exists") is False:
            continue
        items.append(
            ImportedItem(
                external_id=f"{system}/{str(path).removeprefix('./')}" if system else str(path),
                title=str(name),
                platform=str(g.get("system_name") or system) or None,
                year=_year(g.get("releasedate") or g.get("year")),
            )
        )
    return items


def _json_or_empty(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def pin_problem(answer: dict, *, pin_sent: bool) -> ImporterError:
    """RetroManager refused the sign-in (HTTP 403): the profile needs a PIN, the
    PIN is wrong, or there were too many wrong PINs. Never echoes the PIN."""
    error = str(answer.get("error") or "")
    if error.startswith("Too many wrong PINs"):
        wait = re.search(r"\d+ seconds", error)
        return ImporterError(
            "RetroManager is pausing sign-ins for this profile after too many wrong PINs"
            + (f" (try again in {wait.group(0)})" if wait else "")
            + ". Check the PIN in Settings (RETROMANAGER_PIN).",
            auth=True,
        )
    if not pin_sent:
        return ImporterError(
            "That RetroManager profile asks for a PIN. Enter it in Settings (RETROMANAGER_PIN), "
            "or use a player profile, which needs none.",
            auth=True,
        )
    return ImporterError(
        "RetroManager did not accept the PIN for that profile. Check the PIN in Settings (RETROMANAGER_PIN).",
        auth=True,
    )


class RetroManagerImporter(Importer):
    key = "retro"
    label = "RetroManager"
    group = "retro"
    short = "RETRO"
    color = "#F5B544"
    method = "Reads RetroManager's systems and games through its API on the home network. Read only."
    credentials = (
        Credential(
            "RetroManager address",
            "RETROMANAGER_URL",
            optional=True,
            kind="url",
            hint="The address you open RetroManager at, such as http://<server>:<port>",
        ),
        Credential(
            "Player profile (only if RetroManager login is on)",
            "RETROMANAGER_PROFILE",
            optional=True,
            kind="text",
            hint="The profile's name as RetroManager shows it. A player profile needs no PIN.",
        ),
        Credential(
            "Profile PIN (only if that profile asks for one)",
            "RETROMANAGER_PIN",
            optional=True,
            kind="pin",
            hint="The 4 to 8 digit PIN you type when signing in to RetroManager as that profile.",
        ),
        Credential(
            "Export file path (instead of the address)",
            "RETROMANAGER_EXPORT_FILE",
            optional=True,
            kind="path",
            hint="A RetroManager JSON export, as a path inside the GameManager container",
        ),
    )

    def is_configured(self) -> bool:
        return self.config.has("RETROMANAGER_URL") or self.config.has("RETROMANAGER_EXPORT_FILE")

    def missing(self) -> list[str]:
        return [] if self.is_configured() else ["RETROMANAGER_URL or RETROMANAGER_EXPORT_FILE"]

    # ------------------------------------------------------------------ HTTP
    def _get(self, base: str, path: str) -> Any:
        try:
            resp = self.client.get(base.rstrip("/") + path, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach RetroManager: {type(exc).__name__}") from None
        if 300 <= resp.status_code < 400:
            raise redirected(resp.status_code)
        if resp.status_code == 401:
            raise ImporterError(
                "RetroManager asks to sign in. Enter a profile in Settings (RETROMANAGER_PROFILE).",
                auth=True,
            )
        if resp.status_code == 403:
            raise ImporterError("RetroManager refused the request for this profile.", auth=True)
        if resp.status_code == 404:
            raise ImporterError(f"No RetroManager API at that address (HTTP 404). {ADDRESS_HELP}")
        if resp.status_code >= 400:
            raise ImporterError(f"RetroManager answered HTTP {resp.status_code}.")
        try:
            body = resp.json()
        except ValueError:
            raise not_retromanager(resp) from None
        if not isinstance(body, dict):
            raise not_retromanager(resp)
        if isinstance(body, dict) and body.get("success") is False:
            raise ImporterError("RetroManager reported an error.")
        return body

    def _sign_in(self, base: str) -> None:
        profile = self.config.secret("RETROMANAGER_PROFILE")
        pin = self.config.secret("RETROMANAGER_PIN")
        if not profile:
            if pin:
                raise ImporterError(
                    "A RetroManager PIN is set but no profile. Enter the profile name in Settings "
                    "(RETROMANAGER_PROFILE).",
                    auth=True,
                )
            return
        body = {"profile": profile}
        if pin:
            body["pin"] = pin
        try:
            resp = self.client.post(base.rstrip("/") + "/api/accounts/login", json=body)
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach RetroManager: {type(exc).__name__}") from None
        if 300 <= resp.status_code < 400:
            raise redirected(resp.status_code)
        answer = _json_or_empty(resp)
        if resp.status_code == 403:
            raise pin_problem(answer, pin_sent=bool(pin))
        if resp.status_code == 404:
            if answer.get("error") == "Unknown profile":
                raise ImporterError(
                    "RetroManager has no profile with that name. Check the profile in Settings "
                    "(RETROMANAGER_PROFILE): it must match exactly.",
                    auth=True,
                )
            raise ImporterError(f"No RetroManager sign-in at that address. {ADDRESS_HELP}")
        if resp.status_code >= 400:
            raise ImporterError(
                "RetroManager did not accept the profile. Check the profile in Settings.", auth=True
            )
        token = resp.cookies.get(LOGIN_COOKIE)
        if token:
            self.client.cookies.set(LOGIN_COOKIE, token)

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        base = base_address(self.config.secret("RETROMANAGER_URL"))
        if not base:
            if self.config.has("RETROMANAGER_EXPORT_FILE"):
                return parse_export(self._read_file(self.config.secret("RETROMANAGER_EXPORT_FILE")))
            raise ImporterError("Enter a RetroManager address or export file path in Settings.", auth=True)
        self._sign_in(base)
        systems = self._get(base, "/api/systems").get("systems", [])
        items: list[ImportedItem] = []
        for s in systems:
            name = s.get("name")
            if not name or not (s.get("game_count") or s.get("rom_count")):
                continue
            games = self._get(base, f"/api/systems/{quote(str(name), safe='')}/games").get("games", [])
            items.extend(to_items(base, str(name), str(s.get("full_name") or name), games))
        return items

    def test(self) -> str:
        base = base_address(self.config.secret("RETROMANAGER_URL"))
        if not base:
            return super().test()
        self._sign_in(base)
        systems = self._get(base, "/api/systems").get("systems", [])
        return f"Connection works. {len(systems)} systems visible."

    @staticmethod
    def _read_file(path: str) -> Any:
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            raise ImporterError("The RetroManager export file was not found.") from None
        except (OSError, ValueError):
            raise ImporterError("The RetroManager export file could not be read as JSON.") from None
