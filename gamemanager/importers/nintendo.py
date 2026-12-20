"""Nintendo Account importer (unofficial): Switch and Switch 2.

Nintendo publishes no library API for other apps. This uses the same calls as
Playnite's community Nintendo add-on and other open-source tools:

* sign-in: the Nintendo Store app's public sign-in (OAuth with PKCE). The user
  signs in on accounts.nintendo.com in their own browser and copies the link
  behind the "Select this account" button (it starts ``npf…://auth#``). The
  server swaps the one-time code in it for a session token, which lasts about
  two years, and keeps only that and the short-lived tokens;
* digital library: the Nintendo Account portal's Virtual Game Cards list
  (a GraphQL query on ``*.savanna.srv.nintendo.net``). Every game with a
  digital licence, played or not, Switch and Switch 2. It needs the account's
  country, read from the sign-in;
* play history: the Nintendo Store app's play history. Every game launched on
  the account, cartridges included, with minutes played and dates.

A game that is only in the play history was most likely played from a
cartridge (or is free to play). Add-on-only cards (DLC for a game on a
cartridge) are skipped, and so are the Nintendo Switch Online apps, which come
with the subscription.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlencode

from ..vault import StorageUnavailable, lock_for
from .base import ExtraOption, ImportedItem, ImporterError, ImportOptions
from .login import LoginImporter
from .psn import iso_utc

ACCOUNTS = "https://accounts.nintendo.com/connect/1.0.0"
AUTHORIZE_URL = f"{ACCOUNTS}/authorize"
SESSION_TOKEN_URL = f"{ACCOUNTS}/api/session_token"  # noqa: S105 - a URL, not a secret
TOKEN_URL = f"{ACCOUNTS}/api/token"  # noqa: S105 - a URL, not a secret
PROFILE_URL = "https://api.accounts.nintendo.com/2.0.0/users/me"
PLAY_HISTORY_URL = "https://app-api.znej.nintendo.com/api/v2.0/users/me/play_histories"
VGC_URL = "https://wb.lp1.savanna.srv.nintendo.net/graphql"
# The Nintendo Store app's public client, as nintendo-go, ns-play-history and
# others use it. It names the app, not a person.
CLIENT_ID = "5c38e31cd085304b"  # personal-data: allow (Nintendo Store app's public client id)
REDIRECT_URI = f"npf{CLIENT_ID}://auth"
SCOPE = "openid user user.mii user.email user.links[].id"
APP_USER_AGENT = "com.nintendo.znej/3.0.3 (iOS/26.0.1)"
# The account portal's public GraphQL client (the same for everyone, sent by
# the portal page to every visitor).
SAVANNA_CLIENT_ID = "cb610bc1048f7abce1a9a81a5cdb9b63b2add68c8bf5a4616e5eb8ea27b9e7ba"  # personal-data: allow (portal's public client)
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/138.0.0.0 Safari/537.36"  # personal-data: allow (a browser version, not an address)
)
VGC_SHOP_ID = 3  # "off the console": the web portal's shop
VGC_PAGE = 300
VGC_MAX_PAGES = 20
LOCALE = "en-GB"
SESSION_DAYS = 730
PENDING_KEY = "nintendo-pending"
PENDING_TTL = 20 * 60  # a sign-in link stays usable this long
STORE_SEARCH = "https://www.nintendo.com/en-gb/Search/Search-299117.html?q={query}"
CHANGED = "Nintendo changed something, so {what} could not be read. Check for a GameManager update."

# Hardware codes: the play history says HAC (Switch) and BEE (Switch 2); the
# Virtual Game Cards say NX and OUNCE.
PLATFORMS = {"HAC": "Switch", "NX": "Switch", "BEE": "Switch 2", "OUNCE": "Switch 2"}

VGC_QUERY = """
query getVgcs(
  $idToken: String!
  $country: CountryCode!
  $language: LanguageCode!
  $shopId: Int!
  $limit: Int!
  $nasLanguage: String!
  $offset: Int!
  $order: RequestableVgcViewOrder!
  $sortBy: RequestableVgcViewSortBy!
) @inContext(country: $country, language: $language, shopId: $shopId) {
  account {
    vgc {
      vgcViews(
        idToken: $idToken
        limit: $limit
        nasLanguage: $nasLanguage
        offset: $offset
        order: $order
        sortBy: $sortBy
        isHidden: false
      ) {
        offsetInfo { total offset }
        views {
          applicationId
          applicationName
          apparentPlatform
          hasReleasedApplication
          hasReleasedAddOnContents
        }
      }
    }
  }
}
"""

_PASTED_LINK = re.compile(r"npf[0-9a-f]{16}://auth#\S+", re.I)
_SUBSCRIPTION_APP = re.compile(r"nintendo switch online|^nintendo classics", re.I)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwt_claims(token: str | None) -> dict[str, Any]:
    """The claims of a JWT, unchecked (only used to read the country)."""
    try:
        part = str(token).split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def country_of(value: Any) -> str | None:
    text = str(value or "").strip()
    return text.upper() if re.fullmatch(r"[A-Za-z]{2}", text) else None


def platform_name(code: Any) -> str | None:
    """Switch or Switch 2 for a hardware code; None for any other console (Wii U, 3DS...).

    A missing code is taken as Switch, since the account data is Switch-only."""
    text = str(code or "").strip().upper()
    if not text:
        return "Switch"
    return PLATFORMS.get(text)


def is_subscription_app(name: str) -> bool:
    return bool(_SUBSCRIPTION_APP.search(name))


class NintendoImporter(LoginImporter):
    key = "nintendo"
    label = "Nintendo Account"
    group = "console"
    short = "NIN"
    color = "#E60012"
    store_name = "Nintendo"
    code_name = "sign-in link"
    method = (
        "Unofficial: your Nintendo Account's Virtual Game Cards (every digital game) and play history "
        "(games played, cartridges included, with time played), read with the Nintendo Store app's "
        "sign-in, as Playnite's Nintendo add-on does. Sign in once from Settings; the login is kept on "
        "the server."
    )
    supports_wishlist = False
    supports_dlc = False
    login_button = "Open Nintendo sign-in"
    paste_label = "Paste the link address here (it starts npf…://auth#)"
    login_steps = (
        "Press “Open Nintendo sign-in” and sign in to your Nintendo Account. A PC browser is easiest.",
        "A page with a red “Select this account” button appears. Don't press it: right-click it (or long-press "
        "on a phone) and choose “Copy link address”. The link starts with npf and a string of letters, then ://auth#.",
        "Come back here, paste it below and press Connect within a few minutes. The link works once; if it "
        "is refused, reload this page and start again.",
    )
    notes = (
        "Unofficial: Nintendo publishes no library API for other apps. This pretends to be Nintendo's own "
        "Store app, which their terms don't allow. Tools have done this for years without reported bans, "
        "but use it at your own risk. If Nintendo changes something, sync stops with a clear message and "
        "your games stay in the library.",
        "Digital games come from your Virtual Game Cards, played or not. Cartridges only appear once "
        "you have played them (from the play history). Free games you have played show up the same way.",
        "Time played and last played come from Nintendo's play history. Nintendo has no purchase dates, "
        "wishlist or add-on list here. Nintendo Switch Online apps are left out.",
        "The CSV upload under Nintendo Switch still works for anything missing, such as cartridges never played.",
        "The login lasts about two years. If it lapses, sign in again here.",
    )
    extra_options = (
        ExtraOption(
            "vgc",
            "Digital library (Virtual Game Cards)",
            "Every digital game, played or not. Turn off if Nintendo changes it and sync keeps failing; "
            "the play history still works on its own.",
            default=True,
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []
        self._fresh: dict[str, Any] | None = None

    # ----------------------------------------------------------------- auth
    def _pending(self, *, new: bool = False) -> dict[str, Any] | None:
        """The PKCE verifier and state for the sign-in link Settings shows. Kept
        for a while so reloading Settings doesn't break a sign-in in progress."""
        if not self.vault.available:
            return None
        with lock_for(f"token:{PENDING_KEY}"):
            current = self.vault.get(PENDING_KEY)
            if not new and current and float(current.get("created") or 0) > time.time() - PENDING_TTL:
                return current
            fresh = {
                "state": _b64url(secrets.token_bytes(36)),
                "verifier": _b64url(secrets.token_bytes(32)),
                "created": time.time(),
            }
            try:
                self.vault.put(PENDING_KEY, fresh)
            except (OSError, StorageUnavailable):
                return None
            return fresh

    def login_url(self) -> str:
        pending = self._pending() or {"state": "", "verifier": ""}
        challenge = _b64url(hashlib.sha256(pending["verifier"].encode()).digest())
        return f"{AUTHORIZE_URL}?" + urlencode(
            {
                "state": pending["state"],
                "redirect_uri": REDIRECT_URI,
                "client_id": CLIENT_ID,
                "scope": SCOPE,
                "response_type": "session_token_code",
                "session_token_code_challenge": challenge,
                "session_token_code_challenge_method": "S256",
                "theme": "login_form",
            }
        )

    def extract(self, pasted: str) -> str | None:
        text = (pasted or "").strip().strip("\"'")
        m = _PASTED_LINK.search(text)
        if not m:
            if text.startswith("https://accounts.nintendo.com"):
                raise ImporterError(
                    "That is the address of the page, not the link behind the button. Right-click the red "
                    "“Select this account” button, choose “Copy link address” and paste that.",
                    auth=True,
                )
            return None
        fields = parse_qs(m.group(0).split("#", 1)[1])
        code = (fields.get("session_token_code") or [""])[0]
        state = (fields.get("state") or [""])[0]
        if not code:
            return None
        pending = self.vault.get(PENDING_KEY) if self.vault.available else None
        if (
            not pending
            or not state
            or not secrets.compare_digest(state, str(pending.get("state") or ""))
            or float(pending.get("created") or 0) < time.time() - PENDING_TTL
        ):
            raise ImporterError(
                "That sign-in link is from an older sign-in. Reload this page, press “Open Nintendo sign-in” "
                "again and paste the new link.",
                auth=True,
            )
        return code

    def exchange_code(self, code: str) -> dict[str, Any]:
        pending = self.vault.get(PENDING_KEY) or {}
        resp = self.request(
            "POST",
            SESSION_TOKEN_URL,
            "sign-in",
            data={
                "client_id": CLIENT_ID,
                "session_token_code": code,
                "session_token_code_verifier": str(pending.get("verifier") or ""),
            },
            headers={"User-Agent": APP_USER_AGENT, "Accept": "application/json"},
        )
        body = self.json_of(resp, "sign-in")
        session = body.get("session_token") if isinstance(body, dict) else None
        if resp.status_code >= 400 or not isinstance(session, str) or not session:
            raise ImporterError(
                "Nintendo didn't accept that sign-in link. Links work once and only for a few minutes: "
                "reload this page and sign in again.",
                auth=True,
            )
        tokens = self._token_call(session, "sign-in")
        if not tokens.get("country"):
            tokens["country"] = self._profile_country(tokens["access_token"])
        now = time.time()
        tokens.update(
            refresh_token=session, refresh_expires_at=now + SESSION_DAYS * 86400, connected_at=int(now)
        )
        return tokens

    def after_login(self) -> None:
        self.vault.delete(PENDING_KEY)

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        new = self._token_call(refresh_token, "the login")
        if not new.get("country"):
            new.pop("country", None)  # keep the one found at sign-in
        self._fresh = new
        return new

    def _token_call(self, session_token: str, what: str) -> dict[str, Any]:
        resp = self.request(
            "POST",
            TOKEN_URL,
            what,
            json={
                "client_id": CLIENT_ID,
                "session_token": session_token,
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer-session-token",
            },
            headers={"User-Agent": APP_USER_AGENT, "Accept": "application/json"},
        )
        body = self.json_of(resp, what)
        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("access_token"):
            raise ImporterError(
                "The Nintendo login has expired or was signed out. Open Settings and sign in again.",
                auth=True,
            )
        return {
            "access_token": body["access_token"],
            "id_token": body.get("id_token"),
            "expires_at": time.time() + float(body.get("expires_in") or 900),
            "country": country_of(jwt_claims(body.get("id_token")).get("country")),
        }

    def _profile_country(self, access_token: str) -> str | None:
        try:
            resp = self.request(
                "GET",
                PROFILE_URL,
                "the account's country",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "User-Agent": APP_USER_AGENT,
                    "Accept": "application/json",
                },
            )
            body = self.json_of(resp, "the account's country") if resp.status_code < 400 else None
        except ImporterError:
            return None
        return country_of(body.get("country")) if isinstance(body, dict) else None

    def _tokens(self) -> dict[str, Any]:
        access = self.access_token()
        stored = self.vault.get(self.key) or {}
        merged = {**stored, **(self._fresh or {})}
        merged["access_token"] = access
        return merged

    # ------------------------------------------------------------- library
    def play_history(self, access_token: str) -> list[dict[str, Any]]:
        resp = self.request(
            "GET",
            PLAY_HISTORY_URL,
            "play history",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Gentry-Locale": LOCALE,
                "User-Agent": APP_USER_AGENT,
                "Accept": "application/json",
            },
        )
        if resp.status_code in (401, 403):
            raise ImporterError(
                "Nintendo refused the request for play history. Open Settings and sign in again.", auth=True
            )
        if resp.status_code >= 400:
            raise ImporterError(
                f"Nintendo answered HTTP {resp.status_code} for play history. "
                + CHANGED.format(what="the play history")
            )
        body = self.json_of(resp, "play history")
        rows = body.get("playHistories") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise ImporterError(CHANGED.format(what="the play history"))
        return [r for r in rows if isinstance(r, dict)]

    def virtual_game_cards(self, id_token: str, country: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        offset = 0
        for _ in range(VGC_MAX_PAGES):
            resp = self.request(
                "POST",
                VGC_URL,
                "the digital library",
                json={
                    "operationName": "getVgcs",
                    "query": VGC_QUERY,
                    "variables": {
                        "idToken": id_token,
                        "country": country,
                        "language": "en",
                        "nasLanguage": "en-US",
                        "shopId": VGC_SHOP_ID,
                        "limit": VGC_PAGE,
                        "offset": offset,
                        "order": "DESC",
                        "sortBy": "ACTIVATED_DATE",
                    },
                },
                headers={
                    "Accept": "application/json, text/plain, */*",
                    "Origin": "https://accounts.nintendo.com",
                    "Referer": "https://accounts.nintendo.com/",
                    "User-Agent": BROWSER_USER_AGENT,
                    "x-nintendo-savanna-client-id": SAVANNA_CLIENT_ID,
                },
            )
            if resp.status_code in (401, 403):
                raise ImporterError(
                    "Nintendo refused the request for your Virtual Game Cards. Open Settings and sign in again.",
                    auth=True,
                )
            what = "your Virtual Game Cards"
            if resp.status_code >= 400:
                raise ImporterError(
                    f"Nintendo answered HTTP {resp.status_code} for {what}. " + CHANGED.format(what=what)
                )
            body = self.json_of(resp, what)
            views = None
            if isinstance(body, dict) and not body.get("errors"):
                views = (((body.get("data") or {}).get("account") or {}).get("vgc") or {}).get("vgcViews")
            if not isinstance(views, dict) or not isinstance(views.get("views"), list):
                raise ImporterError(CHANGED.format(what=what))
            page = [v for v in views["views"] if isinstance(v, dict)]
            out.extend(page)
            total = (views.get("offsetInfo") or {}).get("total")
            offset += VGC_PAGE
            if not page or not isinstance(total, int) or offset >= total:
                break
        return out

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        tokens = self._tokens()
        history = self.play_history(tokens["access_token"])
        cards: list[dict[str, Any]] = []
        if options.extras.get("vgc", True):
            country = country_of(tokens.get("country"))
            if not tokens.get("id_token") or not country:
                raise ImporterError(
                    "GameManager couldn't find your Nintendo Account's country, which the digital library "
                    "needs. Sign in again from Settings, or turn off “Digital library” to use the play "
                    "history alone."
                )
            cards = self.virtual_game_cards(str(tokens["id_token"]), country)
        return self.build(cards, history)

    def build(self, cards: list[dict[str, Any]], history: list[dict[str, Any]]) -> list[ImportedItem]:
        items: dict[str, ImportedItem] = {}
        skipped_apps = 0
        addons = 0
        other = 0

        def add(ext: str, name: str, platform: str) -> ImportedItem | None:
            nonlocal skipped_apps
            if is_subscription_app(name):
                skipped_apps += 1
                return None
            item = items.get(ext)
            if item is None:
                item = items[ext] = ImportedItem(
                    external_id=ext,
                    title=name,
                    platform=platform,
                    store_url=STORE_SEARCH.format(query=quote(name)),
                )
            elif platform == "Switch 2" and item.platform != "Switch 2":
                item.platform = "Switch 2"
            return item

        for card in cards:
            ext = str(card.get("applicationId") or "").lower()
            name = str(card.get("applicationName") or "").strip()
            if not ext or not name:
                continue
            if card.get("hasReleasedApplication") is False and card.get("hasReleasedAddOnContents"):
                addons += 1  # add-ons only: the game itself is on a cartridge
                continue
            platform = platform_name(card.get("apparentPlatform"))
            if platform is None:
                other += 1
                continue
            add(ext, name, platform)

        for row in history:
            ext = str(row.get("titleId") or "").lower()
            name = str(row.get("titleName") or "").strip()
            if not ext or not name:
                continue
            platform = platform_name(row.get("deviceType") or row.get("platform"))
            if platform is None:
                other += 1
                continue
            item = add(ext, name, platform)
            if item is None:
                continue
            minutes = row.get("totalPlayedMinutes")
            item.playtime_minutes = int(minutes) if isinstance(minutes, (int, float)) and minutes >= 0 else 0
            item.last_played = iso_utc(row.get("lastPlayedAt")) if row.get("lastPlayedAt") else None

        for item in items.values():
            if item.playtime_minutes is None and history:
                item.playtime_minutes = 0  # a digital game with no play history: never played
        if skipped_apps:
            self.warnings.append(f"{skipped_apps} Nintendo Switch Online apps were left out.")
        if other:
            self.warnings.append(f"{other} titles for other consoles (Wii U, 3DS...) were left out.")
        if addons:
            self.warnings.append(f"{addons} add-on-only Virtual Game Cards were left out.")
        return list(items.values())

    def test(self) -> str:
        tokens = self._tokens()
        played = self.play_history(tokens["access_token"])
        return f"Connection works. Nintendo's play history answered ({len(played)} games played)."
