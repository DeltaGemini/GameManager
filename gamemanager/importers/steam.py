"""Steam importer, using the official Steam Web API.

Needs STEAM_API_KEY and STEAM_ACCOUNT_ID, entered in Settings or set in the server env file. The account
can be given as the 17-digit number, a profile address, a custom profile name,
or the older STEAM_0:x:y and [U:1:n] forms; it is turned into the 17-digit
number before calling Steam. The profile's game details must be public.
"""

from __future__ import annotations

import json
import re

import httpx

from ..art.sources import plain, steam_images
from .base import Credential, ImportedItem, Importer, ImporterError, ImportOptions

API = "https://api.steampowered.com"
STORE_URL = "https://store.steampowered.com/app/{appid}/"
STEAM64_BASE = 76561197960265728  # personal-data: allow (Steam's public base for 64-bit ids)
# IStoreBrowseService item types: 0 game, 4 DLC (others are tools, videos, etc.)
STORE_TYPE_DLC = 4
BATCH = 100

ID_HELP = (
    "Check STEAM_ACCOUNT_ID: use the 17-digit number from your profile address "
    "(steamcommunity.com/profiles/<number>) or your custom profile name."
)


def parse_account(raw: str) -> tuple[str | None, str | None]:
    """Return (steam64, None) when the id can be worked out locally, or
    (None, vanity_name) when Steam has to resolve a custom profile name."""
    value = raw.strip().rstrip("/")
    m = re.search(r"steamcommunity\.com/profiles/(\d+)", value)
    if m:
        value = m.group(1)
    m = re.search(r"steamcommunity\.com/id/([^/?#]+)", value)
    if m:
        return None, m.group(1)
    if re.fullmatch(r"\d{17}", value):
        return value, None
    m = re.fullmatch(r"STEAM_[0-5]:([01]):(\d+)", value, re.IGNORECASE)
    if m:
        return str(STEAM64_BASE + int(m.group(2)) * 2 + int(m.group(1))), None
    m = re.fullmatch(r"\[?U:1:(\d+)\]?", value, re.IGNORECASE)
    if m:
        return str(STEAM64_BASE + int(m.group(1))), None
    if re.fullmatch(r"\d{1,10}", value):  # the short "friend code" account number
        return str(STEAM64_BASE + int(value)), None
    if re.fullmatch(r"[A-Za-z0-9_-]{2,32}", value):
        return None, value
    return None, None


class SteamImporter(Importer):
    key = "steam"
    label = "Steam"
    group = "pc"
    short = "STEAM"
    color = "#66A3D9"
    method = (
        "Official Steam Web API. API key and account ID are entered here (or come from the server env file)."
    )
    credentials = (
        Credential("API key", "STEAM_API_KEY", hint="From steamcommunity.com/dev/apikey"),
        Credential(
            "Account ID",
            "STEAM_ACCOUNT_ID",
            hint="Your 17-digit Steam ID, or your custom profile name",
        ),
    )
    supports_wishlist = True
    supports_dlc = False  # The public API does not list owned DLC; see README.

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []
        self._details: dict[str, dict] = {}

    def _get(self, path: str, params: dict, what: str) -> dict:
        params = {"key": self.config.secret("STEAM_API_KEY"), "format": "json", **params}
        try:
            resp = self.client.get(f"{API}/{path}", params=params)
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach Steam: {type(exc).__name__}") from None
        if resp.status_code in (401, 403):
            raise ImporterError("Steam rejected the API key. Check STEAM_API_KEY.", auth=True)
        if resp.status_code == 400:
            raise ImporterError(f"Steam refused the request for {what} (HTTP 400). {ID_HELP}", auth=True)
        if resp.status_code == 429:
            raise ImporterError("Steam is limiting requests. Try again in a few minutes.")
        if resp.status_code >= 400:
            raise ImporterError(f"Steam answered HTTP {resp.status_code} for {what}.")
        try:
            data = resp.json()
        except ValueError:
            raise ImporterError(f"Steam sent a response that is not JSON for {what}.") from None
        if not isinstance(data, dict):
            raise ImporterError(f"Steam sent an answer GameManager can't read for {what}.")
        return data

    def account_id(self) -> str:
        raw = self.config.secret("STEAM_ACCOUNT_ID")
        steam64, vanity = parse_account(raw)
        if steam64:
            return steam64
        if not vanity:
            raise ImporterError(f"STEAM_ACCOUNT_ID is not a Steam account. {ID_HELP}", auth=True)
        data = self._get("ISteamUser/ResolveVanityURL/v1/", {"vanityurl": vanity}, "the custom profile name")
        resp = data.get("response", {})
        if resp.get("success") != 1 or not resp.get("steamid"):
            raise ImporterError(f"Steam doesn't know that custom profile name. {ID_HELP}", auth=True)
        return str(resp["steamid"])

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        if not self.is_configured():
            raise ImporterError("Missing " + ", ".join(self.missing()), auth=True)
        account = self.account_id()
        data = self._get(
            "IPlayerService/GetOwnedGames/v1/",
            {"steamid": account, "include_appinfo": 1, "include_played_free_games": 1},
            "owned games",
        )
        response = data.get("response", {})
        if "games" not in response:
            raise ImporterError(
                "Steam returned no games. In Steam, set Profile > Edit Profile > Privacy Settings > "
                "Game details to Public.",
                auth=True,
            )
        items = [
            ImportedItem(
                external_id=str(g["appid"]),
                title=g.get("name") or f"Steam app {g['appid']}",
                store_url=STORE_URL.format(appid=g["appid"]),
                playtime_minutes=_minutes(g.get("playtime_forever")),
                last_played=_when(g.get("rtime_last_played")),
            )
            for g in response["games"]
        ]
        if options.wishlist:
            try:
                items.extend(self._wishlist(account, {i.external_id for i in items}))
            except ImporterError as exc:
                # Owned games still count; say what went wrong with the wishlist.
                self.warnings.append(f"Wishlist skipped: {exc}")
        self._add_store_details(items)
        return items

    def _add_store_details(self, items: list[ImportedItem]) -> None:
        """Pictures, developer and blurb for every game, 100 per request. Wishlisted
        games were looked up already for their names; this reuses that."""
        need = [i.external_id for i in items if i.external_id not in self._details]
        self._details.update(self._store_items(need))
        for item in items:
            d = self._details.get(item.external_id)
            if not d:
                continue
            item.images = steam_images(item.external_id, d.get("assets"))
            info = d.get("basic_info") or {}
            item.description = item.description or plain(info.get("short_description"))
            devs = [
                x.get("name") for x in info.get("developers") or [] if isinstance(x, dict) and x.get("name")
            ]
            item.developer = item.developer or (", ".join(devs)[:120] or None)

    def test(self) -> str:
        items = self.fetch(ImportOptions(wishlist=False))
        return f"Connection works. {len(items)} games visible."

    def _wishlist(self, account: str, owned_ids: set[str]) -> list[ImportedItem]:
        data = self._get("IWishlistService/GetWishlist/v1/", {"steamid": account}, "the wishlist")
        appids = [str(i["appid"]) for i in data.get("response", {}).get("items", []) if "appid" in i]
        appids = [a for a in appids if a not in owned_ids]
        self._details.update(self._store_items(appids))
        out = []
        for appid in appids:
            d = self._details.get(appid) or {}
            name, item_type = d.get("name"), d.get("type")
            parent = (d.get("related_items") or {}).get("parent_appid")
            out.append(
                ImportedItem(
                    external_id=appid,
                    title=name or f"Steam app {appid}",
                    status="wishlist",
                    kind="dlc" if item_type == STORE_TYPE_DLC and parent else "game",
                    parent_external_id=str(parent) if parent else None,
                    store_url=STORE_URL.format(appid=appid),
                )
            )
        return out

    def _store_items(self, appids: list[str]) -> dict[str, dict]:
        """Store details by app id: name, type, parent app, short blurb, developers and
        the addresses of its pictures. The wishlist call returns ids only."""
        out: dict[str, dict] = {}
        for start in range(0, len(appids), BATCH):
            chunk = appids[start : start + BATCH]
            payload = {
                "ids": [{"appid": int(a)} for a in chunk],
                "context": {"language": "english", "country_code": "GB"},
                "data_request": {"include_basic_info": True, "include_assets": True},
            }
            try:
                data = self._get(
                    "IStoreBrowseService/GetItems/v1/", {"input_json": json.dumps(payload)}, "game names"
                )
            except ImporterError:
                continue  # nice to have; names fall back to "Steam app N"
            response = data.get("response")
            items = response.get("store_items") if isinstance(response, dict) else None
            for item in items if isinstance(items, list) else []:
                appid = store_item_appid(item)
                # Apps Steam no longer lists come back with success != 1, appid 0 and no details.
                if appid and item.get("success", 1) == 1:
                    out[appid] = item
        return out


def store_item_appid(item) -> str | None:
    """The app id of one GetItems store item. Steam gives ``appid``, and ``id``
    as a plain number (older answers had ``{"appid": n}`` there); an app Steam
    doesn't know any more has ``appid`` 0."""
    if not isinstance(item, dict):
        return None
    for value in (item.get("appid"), item.get("id")):
        if isinstance(value, dict):
            value = value.get("appid")
        if (
            isinstance(value, int | str)
            and not isinstance(value, bool)
            and str(value).isdigit()
            and int(value)
        ):
            return str(int(value))
    return None


def _minutes(value) -> int | None:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _when(unix) -> str | None:
    """Steam's last-played time (Unix seconds; 0 = never) as UTC text."""
    from datetime import UTC, datetime

    try:
        ts = int(unix)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M:%S")
