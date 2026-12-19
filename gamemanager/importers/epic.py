"""Epic Games Store importer (unofficial).

Epic has no public library API. This uses the same sign-in and library calls as
the open-source launcher `legendary` (https://github.com/derrod/legendary) and
Heroic, which in turn use the Epic Games Launcher's own client:

* sign-in: Epic's web login hands out a one-time ``authorizationCode``, which
  is swapped for tokens at Epic's OAuth endpoint (``token_type=eg1``);
* owned games: the launcher's library service lists every item on the account;
* names, DLC and base games: the public catalogue service, one call per item
  (cached in the data folder so later syncs are quick);
* wishlist: the store's GraphQL endpoint, best effort.

Because none of this is a published API, Epic can change it at any time. Every
failure is reported on the Sync page in plain words, and owned games still
import when the wishlist call fails. The launcher client ID is public (it is in
Epic's own launcher and in legendary) and can be overridden with
EPIC_CLIENT_ID / EPIC_CLIENT_SECRET if Epic rotates it.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote, urlencode

from ..art.sources import epic_images, plain
from ..vault import JsonVault
from .base import ImportedItem, ImporterError, ImportOptions
from .login import LoginImporter

# The Epic Games Launcher's public client, as used by legendary and Heroic.
LAUNCHER_CLIENT_ID = "34a02cf8f4414e29b15921876da36f9a"  # personal-data: allow (public launcher client id)
LAUNCHER_CLIENT_SECRET = "daafbccc737745039dffe53d94fc76cf"  # noqa: S105  # personal-data: allow (public launcher client)

OAUTH_URL = "https://account-public-service-prod03.ol.epicgames.com/account/api/oauth/token"
LIBRARY_URL = "https://library-service.live.use1a.on.epicgames.com/library/api/public/items"
CATALOG_URL = (
    "https://catalog-public-service-prod06.ol.epicgames.com/catalog/api/shared/namespace/{ns}/bulk/items"
)
GRAPHQL_URL = "https://launcher.store.epicgames.com/graphql"
STORE_PRODUCT = "https://store.epicgames.com/p/{slug}"
STORE_SEARCH = "https://store.epicgames.com/browse?{query}"
USER_AGENT = "UELauncher/11.0.1-14907503+++Portal+Release-Live Windows/10.0.19041.1.256.64bit"
STORE_USER_AGENT = "EpicGamesLauncher/14.0.8-22004686+++Portal+Release-Live"
MAX_PAGES = 100
CACHE_KEY = "epic-catalog-v2"  # v2 keeps pictures and the blurb too
OLD_CACHE_KEY = "epic-catalog"

WISHLIST_QUERY = """
query wishlistQuery {
  Wishlist {
    wishlistItems {
      elements {
        offerId
        namespace
        offer {
          title
          offerType
          productSlug
          urlSlug
          keyImages { type url }
          catalogNs { mappings(pageType: "productHome") { pageSlug pageType } }
        }
      }
    }
  }
}
"""

# Library entries that are not games: Unreal Engine marketplace items and
# private test sandboxes (what legendary skips too).
SKIP_NAMESPACES = {"ue"}
SKIP_CATEGORIES = {"mods", "engines", "plugins", "assets", "digitalextras"}


def store_link(title: str, slug: str | None = None) -> str:
    if slug:
        return STORE_PRODUCT.format(slug=quote(slug.strip("/").split("/")[-1]))
    return STORE_SEARCH.format(query=urlencode({"q": title}))


def product_slug(meta: dict[str, Any]) -> str | None:
    attrs = meta.get("customAttributes") or {}
    for key in ("com.epicgames.app.productSlug", "productSlug"):
        value = (attrs.get(key) or {}).get("value") if isinstance(attrs.get(key), dict) else None
        if value:
            return str(value)
    return None


class EpicImporter(LoginImporter):
    key = "epic"
    label = "Epic Games"
    group = "pc"
    short = "EPIC"
    color = "#D0D4DC"
    store_name = "Epic"
    method = (
        "Unofficial: Epic's launcher sign-in and library service, the same calls legendary and Heroic use. "
        "Sign in once from Settings; the login is kept on the server."
    )
    supports_wishlist = True
    supports_dlc = True
    login_button = "Open Epic sign-in"
    paste_label = "Paste the authorizationCode (or the whole page)"
    login_steps = (
        "Press “Open Epic sign-in”. It opens Epic's own page in a new tab, on this phone or PC.",
        "Sign in to Epic. You then see a short page of text that includes “authorizationCode”.",
        "Copy the code between the quotes after authorizationCode (or copy the whole page), "
        "come back here, paste it below and press Connect. Codes stop working after a few minutes.",
    )
    notes = (
        "Unofficial: Epic publishes no library API. If Epic changes its service, sync stops with a "
        "clear message until GameManager is updated. Your games stay in the library meanwhile.",
        "The login refreshes itself on every sync. If auto-sync is off for several weeks, "
        "Epic may ask you to sign in again.",
        "The wishlist comes from Epic's store and is the most likely part to break. "
        "If it fails, owned games still import and the Sync page says so.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []

    # ----------------------------------------------------------------- auth
    def _client_auth(self) -> tuple[str, str]:
        return (
            self.config.secret("EPIC_CLIENT_ID") or LAUNCHER_CLIENT_ID,
            self.config.secret("EPIC_CLIENT_SECRET") or LAUNCHER_CLIENT_SECRET,
        )

    def login_url(self) -> str:
        client_id = self._client_auth()[0]
        redirect = f"https://www.epicgames.com/id/api/redirect?clientId={client_id}&responseType=code"
        return "https://www.epicgames.com/id/login?redirectUrl=" + quote(redirect, safe="")

    def _token_call(self, data: dict[str, str], what: str) -> dict[str, Any]:
        resp = self.request(
            "POST",
            OAUTH_URL,
            what,
            data={**data, "token_type": "eg1"},
            auth=self._client_auth(),
            headers={"User-Agent": USER_AGENT},
        )
        body = self.json_of(resp, what)
        if resp.status_code >= 400 or not isinstance(body, dict) or "access_token" not in body:
            error = str((body or {}).get("errorCode", "")) if isinstance(body, dict) else ""
            if "corrective_action" in error:
                raise ImporterError(
                    "Epic wants you to accept something on its website first (new terms or a privacy "
                    "prompt). Sign in at epicgames.com, accept it, then connect again.",
                    auth=True,
                )
            if data.get("grant_type") == "authorization_code":
                raise ImporterError(
                    "Epic didn't accept that code. Codes work once and only for a few minutes: "
                    "press “Open Epic sign-in” again and paste the new code straight away.",
                    auth=True,
                )
            raise ImporterError(
                "The Epic login has expired or was signed out. Open Settings and connect again.", auth=True
            )
        now = time.time()
        return {
            "access_token": body["access_token"],
            "refresh_token": body.get("refresh_token"),
            "expires_at": now + float(body.get("expires_in") or 7200),
            "refresh_expires_at": now + float(body["refresh_expires"])
            if body.get("refresh_expires")
            else None,
            "connected_at": int(now),
        }

    def exchange_code(self, code: str) -> dict[str, Any]:
        return self._token_call({"grant_type": "authorization_code", "code": code}, "sign-in")

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._token_call({"grant_type": "refresh_token", "refresh_token": refresh_token}, "the login")

    def _headers(self, token: str, store: bool = False) -> dict[str, str]:
        return {"Authorization": f"bearer {token}", "User-Agent": STORE_USER_AGENT if store else USER_AGENT}

    # -------------------------------------------------------------- library
    def _library(self, token: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        params: dict[str, Any] = {"includeMetadata": "true"}
        for _ in range(MAX_PAGES):
            resp = self.request(
                "GET", LIBRARY_URL, "the library", params=params, headers=self._headers(token)
            )
            if resp.status_code in (401, 403):
                raise ImporterError(
                    "Epic refused the library request. Open Settings and connect again.", auth=True
                )
            if resp.status_code >= 400:
                raise ImporterError(f"Epic answered HTTP {resp.status_code} for the library.")
            body = self.json_of(resp, "the library")
            if not isinstance(body, dict) or not isinstance(body.get("records"), list):
                raise ImporterError(
                    "Epic's library answer has changed shape. Check for a GameManager update."
                )
            records.extend(r for r in body["records"] if isinstance(r, dict))
            cursor = (body.get("responseMetadata") or {}).get("nextCursor")
            if not cursor:
                break
            params = {"includeMetadata": "true", "cursor": cursor}
        return records

    def _catalog(self, token: str, namespace: str, item_id: str, cache: dict) -> dict[str, Any] | None:
        cache_key = f"{namespace}:{item_id}"
        if cache_key in cache:
            return cache[cache_key]
        resp = self.request(
            "GET",
            CATALOG_URL.format(ns=quote(namespace, safe="")),
            "game details",
            params={
                "id": item_id,
                "includeDLCDetails": "true",
                "includeMainGameDetails": "true",
                "country": "US",
                "locale": "en",
            },
            headers=self._headers(token),
        )
        if resp.status_code >= 400:
            return None
        try:
            body = resp.json()
        except ValueError:
            return None
        meta = body.get(item_id) if isinstance(body, dict) else None
        if not isinstance(meta, dict):
            return None
        # Keep only what the importer reads, so the cache stays small.
        slim = {
            "title": meta.get("title"),
            "categories": [c.get("path") for c in meta.get("categories") or [] if isinstance(c, dict)],
            "mainGameItem": {
                "id": (meta.get("mainGameItem") or {}).get("id"),
                "title": (meta.get("mainGameItem") or {}).get("title"),
            }
            if meta.get("mainGameItem")
            else None,
            "developer": meta.get("developer"),
            "slug": product_slug(meta),
            "images": epic_images(meta.get("keyImages")),
            "description": plain(meta.get("description")),
        }
        cache[cache_key] = slim
        return slim

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        token = self.access_token()
        records = self._library(token)
        cache_vault = JsonVault(self.config.data_dir, "cache")
        cache = (cache_vault.get(CACHE_KEY) or {}) if cache_vault.available else {}
        if cache_vault.available and not cache:
            cache_vault.delete(OLD_CACHE_KEY)  # the first version kept no pictures
        items: list[ImportedItem] = []
        missing_details = 0
        for rec in records:
            ns = str(rec.get("namespace") or "")
            item_id = str(rec.get("catalogItemId") or "")
            if not ns or not item_id or ns in SKIP_NAMESPACES or rec.get("sandboxType") == "PRIVATE":
                continue
            meta = self._catalog(token, ns, item_id, cache)
            if meta is None:
                missing_details += 1
                continue
            if SKIP_CATEGORIES & set(meta.get("categories") or []):
                continue
            title = (meta.get("title") or "").strip()
            if not title:
                continue
            main = meta.get("mainGameItem")
            is_dlc = bool(main and main.get("id")) or "addons" in (meta.get("categories") or [])
            if is_dlc and not options.dlc:
                continue
            items.append(
                ImportedItem(
                    external_id=item_id,
                    title=title,
                    kind="dlc" if is_dlc else "game",
                    parent_external_id=str(main["id"]) if is_dlc and main and main.get("id") else None,
                    parent_title=(main or {}).get("title") if is_dlc else None,
                    store_url=store_link(
                        title if not is_dlc else (main or {}).get("title") or title, meta.get("slug")
                    ),
                    developer=meta.get("developer"),
                    description=meta.get("description"),
                    images=meta.get("images") or {},
                )
            )
        if cache_vault.available:
            try:
                cache_vault.put(CACHE_KEY, cache)
            except OSError:
                pass
        if missing_details:
            self.warnings.append(f"{missing_details} Epic items had no details and were skipped.")
        if options.wishlist:
            try:
                owned = {i.external_id for i in items}
                items.extend(w for w in self._wishlist(token) if w.external_id not in owned)
            except ImporterError as exc:
                self.warnings.append(f"Wishlist skipped: {exc}")
        return items

    def test(self) -> str:
        token = self.access_token()
        records = self._library(token)
        return f"Connection works. Epic lists {len(records)} items on the account."

    # ------------------------------------------------------------- wishlist
    def _wishlist(self, token: str) -> list[ImportedItem]:
        resp = self.request(
            "POST",
            GRAPHQL_URL,
            "the wishlist",
            json={"query": WISHLIST_QUERY, "variables": {}},
            headers={**self._headers(token, store=True), "Content-Type": "application/json"},
        )
        if resp.status_code >= 400:
            raise ImporterError(f"Epic's store answered HTTP {resp.status_code} for the wishlist.")
        body = self.json_of(resp, "the wishlist")
        try:
            elements = body["data"]["Wishlist"]["wishlistItems"]["elements"]
        except (KeyError, TypeError):
            raise ImporterError("Epic's store did not return a wishlist (it may have changed).") from None
        out = []
        for el in elements or []:
            offer = (el or {}).get("offer") or {}
            title = (offer.get("title") or "").strip()
            offer_id = el.get("offerId")
            if not title or not offer_id:
                continue
            mappings = ((offer.get("catalogNs") or {}).get("mappings")) or []
            slug = next((m.get("pageSlug") for m in mappings if m.get("pageSlug")), None)
            slug = slug or offer.get("productSlug") or offer.get("urlSlug")
            # Wishlisted add-ons come without their base game, so they are listed
            # like games; otherwise they would have nothing to hang off.
            out.append(
                ImportedItem(
                    external_id=f"offer:{offer_id}",
                    title=title,
                    status="wishlist",
                    store_url=store_link(title, slug),
                    images=epic_images(offer.get("keyImages")),
                )
            )
        return out
