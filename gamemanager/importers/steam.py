"""Steam importer, using the official Steam Web API.

Needs STEAM_API_KEY and STEAM_ACCOUNT_ID (the 64-bit account number) in the
server env file. The profile's game details must be visible to the key owner.
"""

from __future__ import annotations

import json

import httpx

from .base import Credential, ImportedItem, Importer, ImporterError, ImportOptions

API = "https://api.steampowered.com"
STORE_URL = "https://store.steampowered.com/app/{appid}/"
# IStoreBrowseService item types: 0 game, 4 DLC (others are tools, videos, etc.)
STORE_TYPE_DLC = 4
BATCH = 100


class SteamImporter(Importer):
    key = "steam"
    label = "Steam"
    group = "pc"
    short = "STEAM"
    color = "#66A3D9"
    method = "Official Steam Web API. API key and account ID come from the server env file."
    credentials = (
        Credential("API key", "STEAM_API_KEY"),
        Credential("Account ID", "STEAM_ACCOUNT_ID"),
    )
    supports_wishlist = True
    supports_dlc = False  # The public API does not list owned DLC; see README.

    def _get(self, path: str, params: dict) -> dict:
        params = {"key": self.config.secret("STEAM_API_KEY"), "format": "json", **params}
        try:
            resp = self.client.get(f"{API}/{path}", params=params)
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach Steam: {type(exc).__name__}") from None
        if resp.status_code in (401, 403):
            raise ImporterError("Steam rejected the API key.", auth=True)
        if resp.status_code >= 400:
            raise ImporterError(f"Steam answered HTTP {resp.status_code}.")
        try:
            return resp.json()
        except ValueError:
            raise ImporterError("Steam sent a response that is not JSON.") from None

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        if not self.is_configured():
            raise ImporterError("Missing " + ", ".join(self.missing()), auth=True)
        account = self.config.secret("STEAM_ACCOUNT_ID")
        data = self._get(
            "IPlayerService/GetOwnedGames/v1/",
            {"steamid": account, "include_appinfo": 1, "include_played_free_games": 1},
        )
        response = data.get("response", {})
        if "games" not in response:
            raise ImporterError(
                "Steam returned no games. Check the account ID and that game details are visible.",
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
            items.extend(self._wishlist(account, {i.external_id for i in items}))
        return items

    def _wishlist(self, account: str, owned_ids: set[str]) -> list[ImportedItem]:
        data = self._get("IWishlistService/GetWishlist/v1/", {"steamid": account})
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
                data = self._get("IStoreBrowseService/GetItems/v1/", {"input_json": json.dumps(payload)})
            except ImporterError:
                continue  # names are nice to have; fall back to "Steam app N"
            for item in data.get("response", {}).get("store_items", []):
                appid = str(item.get("appid") or item.get("id", {}).get("appid", ""))
                if not appid:
                    continue
                parent = (item.get("related_items") or {}).get("parent_appid")
                out[appid] = (item.get("name"), item.get("type"), parent)
        return out
