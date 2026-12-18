"""GOG importer (unofficial).

GOG publishes no library API for third parties. This uses the same sign-in as
GOG Galaxy and the open-source launchers built on it (Heroic's gogdl,
lgogdownloader):

* sign-in: GOG's own login page, opened with Galaxy's public client ID, ends on
  an ``embed.gog.com/on_login_success?...&code=...`` address. The user copies
  that address (or just the code) into Settings and the server swaps it for
  tokens at ``auth.gog.com/token``;
* owned games and DLC: ``embed.gog.com/user/data/games`` lists product ids;
* names, types, store pages and DLC links: the public ``api.gog.com/products``
  catalogue, 50 ids per call;
* wishlist: ``embed.gog.com/user/wishlist.json``, best effort.

GOG can change any of this. Failures are reported on the Sync page in plain
words, and owned games still import when the wishlist call fails. The Galaxy
client ID is public and can be overridden with GOG_CLIENT_ID / GOG_CLIENT_SECRET.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

from .base import ImportedItem, ImporterError, ImportOptions
from .login import LoginImporter

GALAXY_CLIENT_ID = "46899977096215655"  # personal-data: allow (GOG Galaxy's public client id)
GALAXY_CLIENT_SECRET = "9d85c43b1482497dbbce61f6e4aa173a433796eeae2ca8c5f6129f2dc4de46d9"  # noqa: S105  # personal-data: allow (public Galaxy client)
REDIRECT_URI = "https://embed.gog.com/on_login_success?origin=client"
AUTH_URL = "https://auth.gog.com/auth"
TOKEN_URL = "https://auth.gog.com/token"  # noqa: S105 - a URL, not a secret
OWNED_URL = "https://embed.gog.com/user/data/games"
WISHLIST_URL = "https://embed.gog.com/user/wishlist.json"
PRODUCTS_URL = "https://api.gog.com/products"
STORE_GAME = "https://www.gog.com/en/game/{slug}"
STORE_SEARCH = "https://www.gog.com/en/games?{query}"
BATCH = 50

GAME_TYPES = {"game", "dlc"}  # 'pack' (bundles) and anything else are left out


def product_link(product: dict[str, Any]) -> str:
    card = (product.get("links") or {}).get("product_card")
    if isinstance(card, str) and card.startswith("https://www.gog.com/"):
        return card
    slug = product.get("slug")
    if slug:
        return STORE_GAME.format(slug=slug)
    return STORE_SEARCH.format(query=urlencode({"query": product.get("title") or ""}))


def guess_parent(dlc_title: str, games: dict[str, str]) -> str | None:
    """For a DLC whose base game GOG didn't name, find the owned game whose
    title it starts with ("Base Game - Soundtrack"). Longest title wins."""
    low = dlc_title.lower()
    best = None
    for gid, title in games.items():
        t = title.lower()
        if low.startswith(t) and len(low) > len(t) and not low[len(t)].isalnum():
            if best is None or len(t) > len(games[best]):
                best = gid
    return best


class GOGImporter(LoginImporter):
    key = "gog"
    label = "GOG"
    group = "pc"
    short = "GOG"
    color = "#B57EDC"
    store_name = "GOG"
    method = (
        "Unofficial: GOG Galaxy's sign-in and GOG's account and catalogue services, as Heroic and "
        "lgogdownloader use. Sign in once from Settings; the login is kept on the server."
    )
    supports_wishlist = True
    supports_dlc = True
    login_button = "Open GOG sign-in"
    paste_label = "Paste the address the browser ended on (or just the code)"
    login_steps = (
        "Press “Open GOG sign-in”. It opens GOG's own page in a new tab, on this phone or PC.",
        "Sign in to GOG. The tab then lands on a mostly blank page whose address starts with "
        "embed.gog.com/on_login_success and contains code=.",
        "Copy that whole address from the address bar, come back here, paste it below and press "
        "Connect. Codes stop working after a few minutes.",
    )
    notes = (
        "Unofficial: GOG publishes no library API for other apps. If GOG changes it, sync stops "
        "with a clear message until GameManager is updated. Your games stay in the library meanwhile.",
        "Bundles (packs) are left out; the games inside them are listed on their own.",
        "The wishlist is best effort. If it fails, owned games still import and the Sync page says so.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []

    # ----------------------------------------------------------------- auth
    def _client(self) -> tuple[str, str]:
        return (
            self.config.secret("GOG_CLIENT_ID") or GALAXY_CLIENT_ID,
            self.config.secret("GOG_CLIENT_SECRET") or GALAXY_CLIENT_SECRET,
        )

    def login_url(self) -> str:
        query = urlencode(
            {
                "client_id": self._client()[0],
                "redirect_uri": REDIRECT_URI,
                "response_type": "code",
                "layout": "client2",
            }
        )
        return f"{AUTH_URL}?{query}"

    def _token_call(self, params: dict[str, str], what: str) -> dict[str, Any]:
        client_id, client_secret = self._client()
        resp = self.request(
            "GET",
            TOKEN_URL,
            what,
            params={"client_id": client_id, "client_secret": client_secret, **params},
        )
        body = self.json_of(resp, what)
        if resp.status_code >= 400 or not isinstance(body, dict) or "access_token" not in body:
            if params.get("grant_type") == "authorization_code":
                raise ImporterError(
                    "GOG didn't accept that code. Codes work once and only for a few minutes: "
                    "press “Open GOG sign-in” again and paste the new address straight away.",
                    auth=True,
                )
            raise ImporterError(
                "The GOG login has expired or was signed out. Open Settings and connect again.", auth=True
            )
        now = time.time()
        return {
            "access_token": body["access_token"],
            "refresh_token": body.get("refresh_token"),
            "expires_at": now + float(body.get("expires_in") or 3600),
            "refresh_expires_at": None,
            "connected_at": int(now),
        }

    def exchange_code(self, code: str) -> dict[str, Any]:
        return self._token_call(
            {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI}, "sign-in"
        )

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._token_call({"grant_type": "refresh_token", "refresh_token": refresh_token}, "the login")

    def _auth_get(self, url: str, token: str, what: str) -> Any:
        resp = self.request("GET", url, what, headers={"Authorization": f"Bearer {token}"})
        if resp.status_code in (401, 403):
            raise ImporterError(
                f"GOG refused the request for {what}. Open Settings and connect again.", auth=True
            )
        if resp.status_code >= 400:
            raise ImporterError(f"GOG answered HTTP {resp.status_code} for {what}.")
        return self.json_of(resp, what)

    # -------------------------------------------------------------- catalogue
    def _products(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for start in range(0, len(ids), BATCH):
            chunk = ids[start : start + BATCH]
            resp = self.request(
                "GET",
                PRODUCTS_URL,
                "game names",
                params={"ids": ",".join(chunk), "expand": "dlcs", "locale": "en-US"},
            )
            if resp.status_code >= 400:
                continue
            try:
                body = resp.json()
            except ValueError:
                continue
            for product in body if isinstance(body, list) else []:
                if isinstance(product, dict) and product.get("id") is not None:
                    out[str(product["id"])] = product
        return out

    @staticmethod
    def _dlc_ids(product: dict[str, Any]) -> list[str]:
        dlcs = product.get("dlcs")
        if isinstance(dlcs, dict):
            dlcs = dlcs.get("products") or []
        expanded = product.get("expanded_dlcs") or []
        ids = []
        for d in list(dlcs or []) + list(expanded):
            if isinstance(d, dict) and d.get("id") is not None:
                ids.append(str(d["id"]))
        return ids

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        token = self.access_token()
        data = self._auth_get(OWNED_URL, token, "owned games")
        owned_ids = [str(i) for i in (data or {}).get("owned", [])] if isinstance(data, dict) else None
        if owned_ids is None:
            raise ImporterError("GOG's owned-games answer has changed shape. Check for a GameManager update.")
        products = self._products(owned_ids)
        if owned_ids and not products:
            raise ImporterError("GOG's catalogue did not return any game names. Try again later.")
        games = {
            pid: str(p.get("title") or "").strip()
            for pid, p in products.items()
            if p.get("game_type", "game") == "game" and p.get("title")
        }
        parent_of: dict[str, str] = {}
        for gid in games:
            for dlc_id in self._dlc_ids(products[gid]):
                parent_of.setdefault(dlc_id, gid)
        items: list[ImportedItem] = []
        for pid in owned_ids:
            p = products.get(pid)
            if not p:
                continue
            kind = p.get("game_type", "game")
            title = str(p.get("title") or "").strip()
            if kind not in GAME_TYPES or not title:
                continue
            if kind == "dlc":
                if not options.dlc:
                    continue
                parent = parent_of.get(pid) or guess_parent(title, games)
                items.append(
                    ImportedItem(
                        external_id=pid,
                        title=title,
                        kind="dlc",
                        parent_external_id=parent,
                        store_url=product_link(products[parent]) if parent else product_link(p),
                    )
                )
            else:
                items.append(ImportedItem(external_id=pid, title=title, store_url=product_link(p)))
        missing = len([i for i in owned_ids if i not in products])
        if missing:
            self.warnings.append(f"{missing} GOG items had no catalogue entry and were skipped.")
        if options.wishlist:
            try:
                have = {i.external_id for i in items} | set(owned_ids)
                items.extend(w for w in self._wishlist(token) if w.external_id not in have)
            except ImporterError as exc:
                self.warnings.append(f"Wishlist skipped: {exc}")
        return items

    def test(self) -> str:
        token = self.access_token()
        data = self._auth_get(OWNED_URL, token, "owned games")
        count = len(data.get("owned", [])) if isinstance(data, dict) else 0
        return f"Connection works. GOG lists {count} products on the account."

    def _wishlist(self, token: str) -> list[ImportedItem]:
        data = self._auth_get(WISHLIST_URL, token, "the wishlist")
        wished = (data or {}).get("wishlist") if isinstance(data, dict) else None
        if isinstance(wished, dict):
            ids = [str(k) for k, v in wished.items() if v]
        elif isinstance(wished, list):
            ids = [str(k) for k in wished]
        else:
            raise ImporterError("GOG did not return a wishlist (it may have changed).")
        products = self._products(ids)
        out = []
        for pid in ids:
            p = products.get(pid)
            if not p or p.get("game_type", "game") not in GAME_TYPES or not p.get("title"):
                continue
            out.append(
                ImportedItem(
                    external_id=pid,
                    title=str(p["title"]).strip(),
                    status="wishlist",
                    store_url=product_link(p),
                )
            )
        return out
