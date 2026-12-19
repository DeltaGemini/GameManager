"""PlayStation importer (unofficial).

Sony publishes no library API for other apps. This uses the same calls as the
open-source psn-api and psnawp libraries and the PlayStation website:

* sign-in: the user signs in on playstation.com, opens Sony's ``ssocookie``
  page in the same browser and pastes the NPSSO it shows into Settings. The
  server swaps the NPSSO for an authorisation code and then for tokens, with
  the PlayStation app's public client, and keeps only the tokens. The NPSSO
  is not stored;
* bought games: the website's purchased-games list (a "persisted" GraphQL
  query on ``web.np.playstation.com``), PS4 and PS5 only.

Only games bought outright are kept. Entries whose ``membership`` is anything
other than ``NONE`` (PS Plus monthly games, the PS Plus catalogue) are left
out. Sony changes the persisted query's hash from time to time; when it does,
sync stops with a plain message until GameManager is updated.
"""

from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from .base import ImportedItem, ImporterError, ImportOptions
from .login import LoginImporter

AUTH_BASE = "https://ca.account.sony.com/api/authz/v3/oauth"
AUTHORIZE_URL = f"{AUTH_BASE}/authorize"
TOKEN_URL = f"{AUTH_BASE}/token"  # noqa: S105 - a URL, not a secret
SIGN_IN_URL = "https://www.playstation.com/"
NPSSO_URL = "https://ca.account.sony.com/api/v1/ssocookie"
GRAPHQL_URL = "https://web.np.playstation.com/api/graphql/v1/op"
# The PlayStation app's public client, as psn-api and psnawp use it.
APP_CLIENT_ID = "09515159-7237-4370-9b40-3806e67c0891"  # personal-data: allow (Sony's public app client id)
APP_BASIC_AUTH = "MDk1MTUxNTktNzIzNy00MzcwLTliNDAtMzgwNmU2N2MwODkxOnVjUGprYTV0bnRCMktxc1A="  # noqa: S105  # personal-data: allow (public app client)
APP_REDIRECT = "com.scee.psxandroid.scecompcall://redirect"
SCOPE = "psn:mobile.v2.core psn:clientapp"
# Persisted query for the "Purchased" tab of library.playstation.com. Sony
# changes this now and then; keep it in this one place.
PURCHASED_HASH = "827a423f6a8ddca4107ac01395af2ec0eafd8396fc7fa204aaf9b7ed2eefa168"
PAGE_SIZE = 24
MAX_PAGES = 200
STORE_CONCEPT = "https://store.playstation.com/concept/{id}"
STORE_PRODUCT = "https://store.playstation.com/product/{id}"
STORE_SEARCH = "https://store.playstation.com/search/{query}"
PLATFORM_NAMES = {"PS5": "PS5", "PS4": "PS4"}
CHANGED = "PlayStation changed its website, so the purchased-games list could not be read. Check for a GameManager update."


def store_link(game: dict[str, Any]) -> str:
    if game.get("conceptId"):
        return STORE_CONCEPT.format(id=game["conceptId"])
    if game.get("productId"):
        return STORE_PRODUCT.format(id=game["productId"])
    return STORE_SEARCH.format(query=quote(str(game.get("name") or "")))


def is_bought(game: dict[str, Any]) -> bool:
    """True for a game bought outright; False for PS Plus and other
    subscription entries. A missing membership counts as not bought."""
    return str(game.get("membership") or "").upper() == "NONE"


class PSNImporter(LoginImporter):
    key = "psn"
    label = "PlayStation"
    group = "console"
    short = "PS"
    color = "#5C86E8"
    store_name = "PlayStation"
    code_field = "npsso"
    code_name = "NPSSO"
    method = (
        "Unofficial: the PlayStation website's purchased-games list, signed in with the PlayStation "
        "app's sign-in (as the open-source psn-api and psnawp use). Sign in once from Settings; the "
        "login is kept on the server."
    )
    supports_wishlist = False
    supports_dlc = False
    login_button = "Open playstation.com"
    paste_label = "Paste the NPSSO (or the whole page it is on)"
    login_steps = (
        "Press “Open playstation.com” and sign in to your PlayStation account there, on this phone or PC.",
        "In the same browser, open ca.account.sony.com/api/v1/ssocookie. It shows one line like "
        '{"npsso":"…"} with 64 letters and digits.',
        "Copy that line (or just the 64 characters), come back here, paste it below and press Connect. "
        "Treat it like a password: it is swapped for a login straight away and not kept.",
    )
    notes = (
        "Unofficial: Sony publishes no library API for other apps. If PlayStation changes its website, "
        "sync stops with a clear message until GameManager is updated. Your games stay in the library meanwhile.",
        "Only games you bought are imported. PS Plus monthly games and the PS Plus catalogue are left out.",
        "PS4 and PS5 games only: PS3 and Vita purchases are not in this list. Add those by hand.",
        "Add-ons and the PlayStation Store wishlist are not available from this list. DLC lists can "
        "still come from metadata.",
        "The login lasts about two months and is renewed on each sync. If it lapses, paste a new NPSSO.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []

    # ----------------------------------------------------------------- auth
    def login_url(self) -> str:
        return SIGN_IN_URL

    def exchange_code(self, code: str) -> dict[str, Any]:
        """``code`` is the pasted NPSSO. It is used once, here, and dropped."""
        query = urlencode(
            {
                "access_type": "offline",
                "client_id": APP_CLIENT_ID,
                "redirect_uri": APP_REDIRECT,
                "response_type": "code",
                "scope": SCOPE,
            }
        )
        resp = self.request("GET", f"{AUTHORIZE_URL}?{query}", "sign-in", headers={"Cookie": f"npsso={code}"})
        location = resp.headers.get("location", "")
        auth_code = None
        if resp.status_code in (301, 302, 303, 307) and "?" in location:
            auth_code = (parse_qs(urlsplit(location).query).get("code") or [None])[0]
        if not auth_code:
            raise ImporterError(
                "PlayStation didn't accept that NPSSO. Sign in on playstation.com again, reopen the "
                "ssocookie page and paste the new value straight away.",
                auth=True,
            )
        return self._token_call(
            {
                "code": auth_code,
                "redirect_uri": APP_REDIRECT,
                "grant_type": "authorization_code",
                "token_format": "jwt",
            },
            "sign-in",
        )

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._token_call(
            {
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
                "token_format": "jwt",
                "scope": SCOPE,
            },
            "the login",
        )

    def _token_call(self, form: dict[str, str], what: str) -> dict[str, Any]:
        resp = self.request(
            "POST",
            TOKEN_URL,
            what,
            data=form,
            headers={"Authorization": f"Basic {APP_BASIC_AUTH}"},
        )
        body = self.json_of(resp, what)
        if resp.status_code >= 400 or not isinstance(body, dict) or "access_token" not in body:
            if form.get("grant_type") == "authorization_code":
                raise ImporterError(
                    "PlayStation didn't finish the sign-in. Paste a new NPSSO and try again.", auth=True
                )
            raise ImporterError(
                "The PlayStation login has expired or was signed out. Open Settings and paste a new NPSSO.",
                auth=True,
            )
        now = time.time()
        refresh_for = body.get("refresh_token_expires_in")
        return {
            "access_token": body["access_token"],
            "refresh_token": body.get("refresh_token"),
            "expires_at": now + float(body.get("expires_in") or 3600),
            "refresh_expires_at": now + float(refresh_for) if refresh_for else None,
            "connected_at": int(now),
        }

    # ------------------------------------------------------------- library
    def _page(self, token: str, start: int) -> dict[str, Any]:
        variables = {
            "isActive": True,
            "platform": ["ps4", "ps5"],
            "size": PAGE_SIZE,
            "start": start,
            "sortBy": "ACTIVE_DATE",
            "sortDirection": "desc",
        }
        extensions = {"persistedQuery": {"version": 1, "sha256Hash": PURCHASED_HASH}}
        resp = self.request(
            "GET",
            GRAPHQL_URL,
            "purchased games",
            params={
                "operationName": "getPurchasedGameList",
                "variables": json.dumps(variables, separators=(",", ":")),
                "extensions": json.dumps(extensions, separators=(",", ":")),
            },
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        if resp.status_code in (401, 403):
            raise ImporterError(
                "PlayStation refused the request for purchased games. Open Settings and paste a new NPSSO.",
                auth=True,
            )
        if resp.status_code >= 400:
            raise ImporterError(
                f"PlayStation answered HTTP {resp.status_code} for purchased games. {CHANGED}"
            )
        body = self.json_of(resp, "purchased games")
        found = (
            ((body or {}).get("data") or {}).get("purchasedTitlesRetrieve")
            if isinstance(body, dict)
            else None
        )
        if not isinstance(found, dict) or not isinstance(found.get("games"), list):
            raise ImporterError(CHANGED)
        return found

    def purchased(self, token: str) -> list[dict[str, Any]]:
        games: list[dict[str, Any]] = []
        start = 0
        for _ in range(MAX_PAGES):
            page = self._page(token, start)
            batch = [g for g in page["games"] if isinstance(g, dict)]
            games.extend(batch)
            info = page.get("pageInfo") if isinstance(page.get("pageInfo"), dict) else {}
            total = info.get("totalCount")
            start += len(page["games"])
            if not page["games"] or info.get("isLast") or (isinstance(total, int) and start >= total):
                break
            if len(page["games"]) < PAGE_SIZE and not isinstance(total, int):
                break
        return games

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        token = self.access_token()
        raw = self.purchased(token)
        by_id: dict[str, ImportedItem] = {}
        platforms: dict[str, list[str]] = {}
        skipped = 0
        for g in raw:
            name = str(g.get("name") or "").strip()
            if not name:
                continue
            if not is_bought(g):
                skipped += 1
                continue
            # The PS4 and PS5 versions of one game share a concept id.
            ext = str(g.get("conceptId") or g.get("productId") or g.get("titleId") or name)
            platform = PLATFORM_NAMES.get(str(g.get("platform") or "").upper())
            if platform:
                have = platforms.setdefault(ext, [])
                if platform not in have:
                    have.append(platform)
            if ext in by_id:
                continue
            image = (g.get("image") or {}).get("url") if isinstance(g.get("image"), dict) else None
            by_id[ext] = ImportedItem(
                external_id=ext,
                title=name,
                store_url=store_link(g),
                images={"cover": image} if isinstance(image, str) and image.startswith("https://") else {},
            )
        for ext, item in by_id.items():
            if platforms.get(ext):
                item.platform = ", ".join(sorted(platforms[ext], reverse=True))
        if skipped:
            self.warnings.append(f"{skipped} PS Plus games were left out.")
        return list(by_id.values())

    def test(self) -> str:
        token = self.access_token()
        page = self._page(token, 0)
        return f"Connection works. PlayStation's purchased-games list answered ({len(page['games'])} on the first page)."
