"""Xbox importer (unofficial).

Microsoft offers no API that lists the games an account bought; the Store's
entitlement service only answers publishers about their own products. What a
Microsoft account can read is its Xbox title history, the list the Xbox app
shows under "My games" for games played on Xbox or Windows. This uses it, with
the same sign-in that the Xbox app and open-source Xbox Live libraries use:

* sign-in: Microsoft's own sign-in page, opened with the Xbox app's public
  client ID, ends on a ``login.live.com/oauth20_desktop.srf?code=...``
  address. The user copies it into Settings and the server swaps it for a
  Microsoft login, which it keeps and renews;
* each sync turns that into an Xbox Live user token and an XSTS token
  (``user.auth.xboxlive.com``, ``xsts.auth.xboxlive.com``). Those are not kept;
* games: ``titlehub.xboxlive.com`` title history, with names, box art, store
  product ids, descriptions, developers and Game Pass flags.

Because the list is "games played", it can include Game Pass titles. Games
marked as in Game Pass are left out unless the user switches on "Include Game
Pass games". A game that was bought and is also in Game Pass is left out too;
add it by hand if it is missing. Settings says all of this.

XBOX_CLIENT_ID in the server's env file swaps in your own Microsoft (Entra)
app's client ID, if you would rather not use the Xbox app's.
"""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote, urlencode

from .base import ExtraOption, ImportedItem, ImporterError, ImportOptions
from .login import LoginImporter

# The Xbox app's public Microsoft account client (as prismarine-auth and others use it).
XBOX_APP_CLIENT_ID = "000000004C12AE6F"  # personal-data: allow (public Xbox app client id)
LIVE_SCOPE = "service::user.auth.xboxlive.com::MBI_SSL"
ENTRA_SCOPE = "XboxLive.signin offline_access"
AUTHORIZE_URL = "https://login.live.com/oauth20_authorize.srf"
TOKEN_URL = "https://login.live.com/oauth20_token.srf"  # noqa: S105 - a URL, not a secret
REDIRECT_URI = "https://login.live.com/oauth20_desktop.srf"
USER_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
TITLEHUB_URL = (
    "https://titlehub.xboxlive.com/users/xuid({xuid})/titles/titlehistory/decoration/"
    "Detail,GamePass,Image,ProductId"
)
STORE_PRODUCT = "https://www.microsoft.com/store/productId/{id}"
STORE_SEARCH = "https://www.xbox.com/search/results/games?{query}"
DEVICE_NAMES = {
    "XboxSeries": "Xbox Series X|S",
    "XboxOne": "Xbox One",
    "Xbox360": "Xbox 360",
    "PC": "PC",
}
IMAGE_KINDS = (
    ("cover", ("BoxArt", "Poster")),
    ("hero", ("SuperHeroArt", "TitledHeroArt", "BrandedKeyArt")),
    ("logo", ("Logo",)),
)
MAX_SCREENSHOTS = 6
XSTS_ERRORS = {
    2148916233: "This Microsoft account has no Xbox profile yet. Sign in once on xbox.com to make one, then connect again.",
    2148916235: "Xbox Live is not available in this account's country.",
    2148916236: "This account needs adult verification on xbox.com before other apps can read it.",
    2148916237: "This account needs adult verification on xbox.com before other apps can read it.",
    2148916238: "This is a child account. An adult in its Microsoft family must allow it, then connect again.",
}
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def https(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url if url.startswith("https://") else None


def title_images(images: Any) -> dict[str, str]:
    by_type: dict[str, str] = {}
    shots: list[str] = []
    for img in images or []:
        if not isinstance(img, dict):
            continue
        url = https(img.get("url"))
        kind = str(img.get("type") or "")
        if not url or not kind:
            continue
        if kind == "Screenshot":
            shots.append(url)
        else:
            by_type.setdefault(kind, url)
    out: dict[str, str] = {}
    for kind, types in IMAGE_KINDS:
        url = next((by_type[t] for t in types if t in by_type), None)
        if url:
            out[kind] = url
    for n, url in enumerate(shots[:MAX_SCREENSHOTS], 1):
        out[f"screenshot_{n}"] = url
    return out


def year_of(value: Any) -> int | None:
    m = re.match(r"^(\d{4})-", str(value or ""))
    year = int(m.group(1)) if m else None
    return year if year and 1970 < year < 2100 else None


class XboxImporter(LoginImporter):
    key = "xbox"
    label = "Xbox"
    group = "console"
    short = "XBOX"
    color = "#6CC04A"
    store_name = "Xbox"
    method = (
        "Unofficial: your Xbox title history (the Xbox app's “My games”), signed in with the Xbox "
        "app's Microsoft sign-in. Sign in once from Settings; the login is kept on the server."
    )
    supports_wishlist = False
    supports_dlc = False
    extra_options = (
        ExtraOption(
            "game_pass",
            "Include Game Pass games",
            "Off: games Xbox marks as in Game Pass are left out, even ones you also bought.",
            default=False,
        ),
    )
    login_button = "Open Microsoft sign-in"
    paste_label = "Paste the address the browser ended on (or just the code)"
    login_steps = (
        "Press “Open Microsoft sign-in”. It opens Microsoft's own page in a new tab, on this phone or PC.",
        "Sign in with the Microsoft account you use on Xbox. The tab then lands on a blank page whose "
        "address starts with login.live.com/oauth20_desktop.srf and contains code=.",
        "Copy that whole address from the address bar, come back here, paste it below and press "
        "Connect. Codes stop working after a few minutes.",
    )
    notes = (
        "Unofficial: Microsoft publishes no API that lists the games an account bought. This reads "
        "your Xbox title history instead: games played or installed on Xbox or Windows with this account.",
        "So it can miss games you bought but never started, and it can include games you only played "
        "through Game Pass or a free trial. Game Pass games are left out unless you switch them on below.",
        "Add-ons and the Xbox wishlist are not available. DLC lists can still come from metadata.",
        "If Microsoft changes the service, sync stops with a clear message until GameManager is "
        "updated. Your games stay in the library meanwhile.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []

    # ----------------------------------------------------------------- auth
    def _client_id(self) -> str:
        return (self.config.secret("XBOX_CLIENT_ID") or "").strip() or XBOX_APP_CLIENT_ID

    def _own_app(self) -> bool:
        return bool(_GUID.match(self._client_id()))

    def _scope(self) -> str:
        return ENTRA_SCOPE if self._own_app() else LIVE_SCOPE

    def login_url(self) -> str:
        query = urlencode(
            {
                "client_id": self._client_id(),
                "response_type": "code",
                "scope": self._scope(),
                "redirect_uri": REDIRECT_URI,
                "prompt": "select_account",
            }
        )
        return f"{AUTHORIZE_URL}?{query}"

    def _token_call(self, form: dict[str, str], what: str) -> dict[str, Any]:
        resp = self.request(
            "POST",
            TOKEN_URL,
            what,
            data={"client_id": self._client_id(), "scope": self._scope(), **form},
        )
        body = self.json_of(resp, what)
        if resp.status_code >= 400 or not isinstance(body, dict) or "access_token" not in body:
            if form.get("grant_type") == "authorization_code":
                raise ImporterError(
                    "Microsoft didn't accept that code. Codes work once and only for a few minutes: "
                    "press “Open Microsoft sign-in” again and paste the new address straight away.",
                    auth=True,
                )
            raise ImporterError(
                "The Xbox login has expired or was signed out. Open Settings and connect again.", auth=True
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
        return self._token_call(
            {"grant_type": "refresh_token", "refresh_token": refresh_token, "redirect_uri": REDIRECT_URI},
            "the login",
        )

    def xbox_live(self) -> tuple[str, str, str]:
        """(user hash, XSTS token, xuid) for this sync. Never stored."""
        ms_token = self.access_token()
        preamble = "d=" if self._own_app() else "t="
        headers = {"x-xbl-contract-version": "1", "Accept": "application/json"}
        resp = self.request(
            "POST",
            USER_AUTH_URL,
            "Xbox Live sign-in",
            json={
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType": "JWT",
                "Properties": {
                    "AuthMethod": "RPS",
                    "SiteName": "user.auth.xboxlive.com",
                    "RpsTicket": f"{preamble}{ms_token}",
                },
            },
            headers=headers,
        )
        if resp.status_code in (400, 401, 403):
            raise ImporterError(
                "Xbox Live refused the Microsoft login. Open Settings and connect again.", auth=True
            )
        if resp.status_code >= 400:
            raise ImporterError(f"Xbox Live answered HTTP {resp.status_code} for the sign-in.")
        user = self.json_of(resp, "Xbox Live sign-in")
        user_token = user.get("Token") if isinstance(user, dict) else None
        if not user_token:
            raise ImporterError(
                "Xbox Live's sign-in answer has changed shape. Check for a GameManager update."
            )
        resp = self.request(
            "POST",
            XSTS_URL,
            "Xbox Live sign-in",
            json={
                "RelyingParty": "http://xboxlive.com",
                "TokenType": "JWT",
                "Properties": {"UserTokens": [user_token], "SandboxId": "RETAIL"},
            },
            headers=headers,
        )
        if resp.status_code == 401:
            try:
                err = int(resp.json().get("XErr") or 0)
            except (ValueError, AttributeError, TypeError):
                err = 0
            raise ImporterError(
                XSTS_ERRORS.get(err, "Xbox Live refused the sign-in. Open Settings and connect again."),
                auth=True,
            )
        if resp.status_code >= 400:
            raise ImporterError(f"Xbox Live answered HTTP {resp.status_code} for the sign-in.")
        xsts = self.json_of(resp, "Xbox Live sign-in")
        try:
            claims = xsts["DisplayClaims"]["xui"][0]
            return str(claims["uhs"]), str(xsts["Token"]), str(claims["xid"])
        except (KeyError, IndexError, TypeError):
            raise ImporterError(
                "Xbox Live's sign-in answer has changed shape. Check for a GameManager update."
            ) from None

    # ------------------------------------------------------------- library
    def titles(self) -> list[dict[str, Any]]:
        uhs, xsts, xuid = self.xbox_live()
        if not xuid.isdigit():
            raise ImporterError(
                "Xbox Live's sign-in answer has changed shape. Check for a GameManager update."
            )
        resp = self.request(
            "GET",
            TITLEHUB_URL.format(xuid=xuid),
            "your games",
            params={"maxItems": "5000"},
            headers={
                "Authorization": f"XBL3.0 x={uhs};{xsts}",
                "x-xbl-contract-version": "2",
                "Accept": "application/json",
                "Accept-Language": "en-GB",
            },
        )
        if resp.status_code in (401, 403):
            raise ImporterError(
                "Xbox refused the request for your games. Open Settings and connect again.", auth=True
            )
        if resp.status_code >= 400:
            raise ImporterError(f"Xbox answered HTTP {resp.status_code} for your games.")
        body = self.json_of(resp, "your games")
        titles = body.get("titles") if isinstance(body, dict) else None
        if not isinstance(titles, list):
            raise ImporterError("Xbox's games answer has changed shape. Check for a GameManager update.")
        return [t for t in titles if isinstance(t, dict)]

    @staticmethod
    def _platform(devices: Any) -> str | None:
        names = [DEVICE_NAMES[d] for d in DEVICE_NAMES if d in (devices or [])]
        return ", ".join(names) or None

    @staticmethod
    def _store_link(title: dict[str, Any]) -> str:
        pid = str(title.get("productId") or "").strip()
        if re.fullmatch(r"[A-Za-z0-9]{12}", pid):
            return STORE_PRODUCT.format(id=pid.upper())
        return STORE_SEARCH.format(query=urlencode({"q": str(title.get("name") or "")}, quote_via=quote))

    def fetch(self, options: ImportOptions) -> list[ImportedItem]:
        include_game_pass = bool(options.extras.get("game_pass", False))
        items: list[ImportedItem] = []
        seen: set[str] = set()
        game_pass = 0
        for t in self.titles():
            name = str(t.get("name") or "").strip()
            if not name or str(t.get("type") or "Game") != "Game":
                continue  # apps such as media players are not games
            if not self._platform(t.get("devices")):
                continue  # phone-only titles
            if (t.get("gamePass") or {}).get("isGamePass") and not include_game_pass:
                game_pass += 1
                continue
            ext = str(t.get("titleId") or t.get("productId") or name)
            if ext in seen:
                continue
            seen.add(ext)
            detail = t.get("detail") if isinstance(t.get("detail"), dict) else {}
            genres = detail.get("genres") if isinstance(detail.get("genres"), list) else []
            images = title_images(t.get("images"))
            if "cover" not in images and https(t.get("displayImage")):
                images["cover"] = https(t.get("displayImage"))
            items.append(
                ImportedItem(
                    external_id=ext,
                    title=name,
                    store_url=self._store_link(t),
                    platform=self._platform(t.get("devices")),
                    year=year_of(detail.get("releaseDate")),
                    genre=", ".join(str(g) for g in genres[:3] if g) or None,
                    developer=(str(detail.get("developerName") or "").strip()[:120] or None),
                    description=(
                        str(detail.get("shortDescription") or detail.get("description") or "").strip() or None
                    ),
                    images=images,
                )
            )
        if game_pass:
            self.warnings.append(f"{game_pass} Game Pass games were left out.")
        return items

    def test(self) -> str:
        count = len(self.titles())
        return f"Connection works. Xbox lists {count} titles in your history."
