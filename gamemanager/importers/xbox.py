"""Xbox importer (unofficial).

Microsoft offers no API that lists the games an account bought; the Store's
entitlement service only answers publishers about their own products. What a
Microsoft account can read is its Xbox title history, the list the Xbox app
shows under "My games" for games played on Xbox or Windows. This uses it, with
the same sign-in that the Xbox app and open-source Xbox Live libraries use:

* sign-in: Microsoft's own sign-in page, opened with the Xbox app's public
  client ID, ends on a ``login.live.com/oauth20_desktop.srf#access_token=...``
  address. That client only hands out tokens this way (the "token" response
  type, as XboxReplay's xboxlive-auth uses it): asking it for a code gives a
  code that the token endpoint then refuses. The user copies the address into
  Settings; the server checks the login with Xbox Live straight away and keeps
  it, renewing it with the refresh token in the same address. A pasted
  ``?code=`` address (own Entra app) is still swapped at the token endpoint;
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

import logging
import re
import time
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlsplit

from .base import ExtraOption, ImportedItem, ImporterError, ImportOptions
from .login import LoginImporter, extract_code

log = logging.getLogger("gamemanager.importers.xbox")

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
# Anything long and token-like is cut out of Microsoft's error text before it
# is shown or logged, in case a description ever echoes a code or token.
_TOKENISH = re.compile(r"[A-Za-z0-9._~$!*+/=%-]{24,}")


def safe_reason(body: Any, status: int) -> str:
    """Microsoft's own reason for refusing, without anything secret-looking."""
    parts: list[str] = []
    if isinstance(body, dict):
        for key in ("error", "error_description", "XErr", "Message", "message"):
            value = body.get(key)
            if value not in (None, ""):
                parts.append(str(value))
    text = ": ".join(parts) or f"HTTP {status}"
    text = _TOKENISH.sub("[removed]", " ".join(text.split()))
    return text[:240]


def tokens_from_address(pasted: str) -> dict[str, str] | None:
    """The tokens in a pasted ``oauth20_desktop.srf#access_token=...`` address
    (or just the part after #). None if there are none."""
    text = (pasted or "").strip().strip("\"'")
    if "access_token=" not in text:
        return None
    fragment = urlsplit(text).fragment if "#" in text else text.split("?", 1)[-1]
    if "access_token=" not in fragment:  # some browsers turn # into ? when copying
        fragment = text.split("#", 1)[-1].split("?", 1)[-1]
    out: dict[str, str] = {}
    for pair in fragment.split("&"):
        name, _, value = pair.partition("=")
        if name in ("access_token", "refresh_token", "expires_in", "error", "error_description"):
            # unquote, not unquote_plus: a literal + in a token is part of it.
            out[name] = unquote(value.strip())
    return out if out.get("access_token") else None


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
    paste_label = "Paste the whole address the browser ended on"
    code_name = "sign-in address"
    login_steps = (
        "Press “Open Microsoft sign-in”. It opens Microsoft's own page in a new tab, on this phone or PC.",
        "Sign in with the Microsoft account you use on Xbox. The tab then lands on a blank page whose "
        "address starts with login.live.com/oauth20_desktop.srf and contains access_token=.",
        "Copy that whole address from the address bar (it is long; select all of it), come back here, "
        "paste it below and press Connect. Do it within the hour.",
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

    def _response_type(self) -> str:
        # The Xbox app's client hands out tokens, not codes; an own Entra app uses codes.
        return "code" if self._own_app() else "token"

    def login_url(self) -> str:
        query = urlencode(
            {
                "client_id": self._client_id(),
                "response_type": self._response_type(),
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
            headers={"Accept": "application/json"},
        )
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code >= 400 or not isinstance(body, dict) or "access_token" not in body:
            reason = safe_reason(body, resp.status_code)
            log.warning("Microsoft refused the Xbox %s (HTTP %s): %s", what, resp.status_code, reason)
            if form.get("grant_type") == "authorization_code":
                raise ImporterError(
                    f"Microsoft didn't accept that code (Microsoft said: {reason}). Press "
                    "“Open Microsoft sign-in” again and paste the new address.",
                    auth=True,
                )
            raise ImporterError(
                f"The Xbox login has expired or was signed out (Microsoft said: {reason}). "
                "Open Settings and connect again.",
                auth=True,
            )
        return self._tokens(body)

    @staticmethod
    def _tokens(body: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        try:
            lifetime = float(body.get("expires_in") or 3600)
        except (TypeError, ValueError):
            lifetime = 3600.0
        return {
            "access_token": str(body["access_token"]),
            "refresh_token": body.get("refresh_token") or None,
            "expires_at": now + lifetime,
            "refresh_expires_at": None,
            "connected_at": int(now),
        }

    def complete_login(self, pasted: str) -> str:
        """Takes the address from Microsoft's sign-in, checks the login with
        Xbox Live before keeping it, and says exactly what went wrong if not."""
        found = tokens_from_address(pasted)
        if found is None and "error=" in (pasted or "") and "code=" not in (pasted or ""):
            query = dict(
                (k, unquote(v.replace("+", " ")))
                for k, _, v in (p.partition("=") for p in re.split(r"[?#&]", pasted.strip()))
                if k in ("error", "error_description")
            )
            reason = safe_reason(query, 0)
            log.warning("Microsoft sign-in for Xbox ended with an error: %s", reason)
            raise ImporterError(
                f"Microsoft's sign-in page reported a problem (Microsoft said: {reason}). Try again.",
                auth=True,
            )
        if found is not None:
            self._pending = self._tokens(found)
        try:
            msg = super().complete_login(pasted)
        finally:
            self._pending = None
        stored = self.vault.get(self.key) or {}
        if not stored.get("refresh_token"):
            msg += " Microsoft gave no refresh token, so you will need to connect again in about a day."
        return msg

    def extract(self, pasted: str) -> str | None:
        if getattr(self, "_pending", None):
            return "address"
        return extract_code(pasted, self.code_field)

    def exchange_code(self, code: str) -> dict[str, Any]:
        tokens = getattr(self, "_pending", None) or self._token_call(
            {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI}, "sign-in"
        )
        # Check the new login with Xbox Live before it replaces the kept one.
        try:
            self.xbox_live(tokens["access_token"])
        except ImporterError as exc:
            log.warning("The new Xbox login was refused by Xbox Live: %s", exc)
            raise ImporterError(
                f"Signed in to Microsoft, but Xbox Live refused the login: {exc}", auth=True
            ) from None
        return tokens

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._token_call(
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            "the login",
        )

    def xbox_live(self, ms_token: str | None = None) -> tuple[str, str, str]:
        """(user hash, XSTS token, xuid) for this sync. Never stored."""
        ms_token = ms_token or self.access_token()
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
            reason = safe_reason(self._json_or_none(resp), resp.status_code)
            log.warning("Xbox Live user sign-in refused (HTTP %s): %s", resp.status_code, reason)
            raise ImporterError(
                f"Xbox Live refused the Microsoft login ({reason}). Open Settings and connect again.",
                auth=True,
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
            log.warning("Xbox Live XSTS sign-in refused (HTTP 401, XErr %s)", err or "none")
            raise ImporterError(
                XSTS_ERRORS.get(
                    err,
                    f"Xbox Live refused the sign-in (XErr {err or 'none'}). Open Settings and connect again.",
                ),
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

    @staticmethod
    def _json_or_none(resp) -> Any:
        try:
            return resp.json()
        except ValueError:
            return None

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
