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
            return resp.json()
        except ValueError:
            raise ImporterError(f"Steam sent a response that is not JSON for {what}.") from None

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
            )
            for g in response["games"]
        ]
        if options.wishlist:
            try:
                items.extend(self._wishlist(account, {i.external_id for i in items}))
            except ImporterError as exc:
                # Owned games still count; say what went wrong with the wishlist.
                self.warnings.append(f"Wishlist skipped: {exc}")
        return items

    def test(self) -> str:
        items = self.fetch(ImportOptions(wishlist=False))
        return f"Connection works. {len(items)} games visible."

    def _wishlist(self, account: str, owned_ids: set[str]) -> list[ImportedItem]:
        data = self._get("IWishlistService/GetWishlist/v1/", {"steamid": account}, "the wishlist")
        appids = [str(i["appid"]) for i in data.get("response", {}).get("items", []) if "appid" in i]
        appids = [a for a in appids if a not in owned_ids]
        details = self._store_items(appids)
        out = []
        for appid in appids:
            name, item_type, parent = details.get(appid, (None, None, None))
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

    def _store_items(self, appids: list[str]) -> dict[str, tuple[str | None, int | None, int | None]]:
        """Look up names for wishlisted apps (the wishlist call returns ids only)."""
        out: dict[str, tuple[str | None, int | None, int | None]] = {}
        for start in range(0, len(appids), BATCH):
            chunk = appids[start : start + BATCH]
            payload = {
                "ids": [{"appid": int(a)} for a in chunk],
                "context": {"language": "english", "country_code": "GB"},
                "data_request": {"include_basic_info": True},
            }
            try:
                data = self._get(
                    "IStoreBrowseService/GetItems/v1/", {"input_json": json.dumps(payload)}, "game names"
                )
            except ImporterError:
                continue  # names are nice to have; fall back to "Steam app N"
            for item in data.get("response", {}).get("store_items", []):
                appid = str(item.get("appid") or item.get("id", {}).get("appid", ""))
                if not appid:
                    continue
                parent = (item.get("related_items") or {}).get("parent_appid")
                out[appid] = (item.get("name"), item.get("type"), parent)
        return out
