"""Shared fixtures. All data in tests is made up."""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from gamemanager.config import load_config
from gamemanager.db import Database
from gamemanager.sync import SyncService
from gamemanager.web import create_app

FIXTURES = Path(__file__).parent / "fixtures"
FAKE_SECRET = "FAKE-not-a-real-key-0000"
FAKE_ACCOUNT = "00000000000000042"
STEAM_WISHLIST_BROKEN = False


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


def steam_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.url.params.get("key") != FAKE_SECRET:
        return httpx.Response(403)
    if path.endswith("/ResolveVanityURL/v1/"):
        if request.url.params.get("vanityurl") == "fictional-player":
            return httpx.Response(200, json={"response": {"steamid": FAKE_ACCOUNT, "success": 1}})
        return httpx.Response(200, json={"response": {"success": 42, "message": "No match"}})
    if request.url.params.get("steamid") not in (None, FAKE_ACCOUNT):
        return httpx.Response(400, text="<html><body>Bad Request</body></html>")
    if path.endswith("/GetOwnedGames/v1/"):
        return httpx.Response(200, json=load_fixture("steam_owned.json"))
    if path.endswith("/GetWishlist/v1/"):
        if STEAM_WISHLIST_BROKEN:
            return httpx.Response(500)
        return httpx.Response(200, json=load_fixture("steam_wishlist.json"))
    if path.endswith("/GetItems/v1/"):
        return httpx.Response(200, json=load_fixture("steam_store_items.json"))
    return httpx.Response(404)


FAKE_PROFILE = "player-one"
FAKE_ADMIN = "admin-one"
FAKE_PIN = "4321"
FAKE_COOKIE = "signed-test-cookie"
RETRO_MEDIA: list[str] = []


def retro_handler(request: httpx.Request) -> httpx.Response:
    """Mimics RetroManager with login switched on."""
    path = request.url.path
    if path == "/api/accounts/login" and request.method == "POST":
        body = json.loads(request.content)
        if body.get("profile") not in (FAKE_PROFILE, FAKE_ADMIN):
            return httpx.Response(404, json={"success": False, "error": "Unknown profile"})
        if body.get("profile") == FAKE_ADMIN and body.get("pin") != FAKE_PIN:
            # RetroManager answers a missing and a wrong PIN the same way.
            return httpx.Response(
                403, json={"success": False, "error": "That's not the PIN.", "pin_needed": True}
            )
        return httpx.Response(
            200, json={"success": True}, headers={"set-cookie": f"rm_profile={FAKE_COOKIE}; HttpOnly; Path=/"}
        )
    if f"rm_profile={FAKE_COOKIE}" not in request.headers.get("cookie", ""):
        return httpx.Response(401, json={"success": False, "error": "Sign in first.", "sign_in": True})
    if path == "/api/systems":
        return httpx.Response(200, json=load_fixture("retromanager_systems.json"))
    if path.startswith("/api/media/"):
        RETRO_MEDIA.append(path)
        if "fanart" in path:
            return httpx.Response(200, content=picture(1920, 1080), headers={"content-type": "image/jpeg"})
        if "screenshots" in path:
            return httpx.Response(404, json={"error": "File not found"})
        return httpx.Response(200, content=picture(640, 900, "PNG"), headers={"content-type": "image/png"})
    games = load_fixture("retromanager_games.json")
    parts = path.split("/")
    if len(parts) == 5 and parts[1:3] == ["api", "systems"] and parts[4] == "games" and parts[3] in games:
        return httpx.Response(200, json=games[parts[3]])
    return httpx.Response(404, json={"success": False})


# Made-up Epic and GOG logins. None of these are real codes or tokens.
EPIC_CODE = "FAKE-EPIC-CODE-0001"
EPIC_ACCESS = "fake-epic-access-token"
EPIC_REFRESH = "fake-epic-refresh-token"
EPIC_ACCESS_2 = "fake-epic-access-token-renewed"
GOG_CODE = "FAKE-GOG-CODE-0001"
GOG_ACCESS = "fake-gog-access-token"
GOG_REFRESH = "fake-gog-refresh-token"
BROKEN = {"epic_wishlist": False, "epic_refresh": False}


def epic_handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host.startswith("account-public-service"):
        if not request.headers.get("authorization", "").startswith("Basic "):
            return httpx.Response(401, json={"errorCode": "errors.com.epicgames.common.oauth.invalid_client"})
        form = dict(httpx.QueryParams(request.content.decode()))
        good = (form.get("grant_type") == "authorization_code" and form.get("code") == EPIC_CODE) or (
            form.get("grant_type") == "refresh_token"
            and form.get("refresh_token") == EPIC_REFRESH
            and not BROKEN["epic_refresh"]
        )
        if not good or form.get("token_type") != "eg1":
            return httpx.Response(
                400, json={"errorCode": "errors.com.epicgames.account.oauth.authorization_code_not_found"}
            )
        access = EPIC_ACCESS if form["grant_type"] == "authorization_code" else EPIC_ACCESS_2
        return httpx.Response(
            200,
            json={
                "access_token": access,
                "expires_in": 7200,
                "refresh_token": EPIC_REFRESH,
                "refresh_expires": 1987200,
                "account_id": "fake-account",
                "displayName": "Fictional Player",
            },
        )
    if request.headers.get("authorization") not in (f"bearer {EPIC_ACCESS}", f"bearer {EPIC_ACCESS_2}"):
        return httpx.Response(
            401, json={"errorCode": "errors.com.epicgames.common.authentication.token_verification_failed"}
        )
    if host.startswith("library-service"):
        page = 2 if request.url.params.get("cursor") == "fake-cursor-2" else 1
        return httpx.Response(200, json=load_fixture(f"epic_library_page{page}.json"))
    if host.startswith("catalog-public-service"):
        item = request.url.params.get("id")
        catalog = load_fixture("epic_catalog.json")
        if item not in catalog:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={item: catalog[item]})
    if host == "launcher.store.epicgames.com" and path == "/graphql":
        if BROKEN["epic_wishlist"]:
            return httpx.Response(403, text="<html>Access denied</html>")
        return httpx.Response(200, json=load_fixture("epic_wishlist.json"))
    return httpx.Response(404)


def gog_handler(request: httpx.Request) -> httpx.Response:
    host, path, params = request.url.host, request.url.path, request.url.params
    if host == "auth.gog.com" and path == "/token":
        good = (params.get("grant_type") == "authorization_code" and params.get("code") == GOG_CODE) or (
            params.get("grant_type") == "refresh_token" and params.get("refresh_token") == GOG_REFRESH
        )
        if not good or not params.get("client_secret"):
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(
            200,
            json={
                "access_token": GOG_ACCESS,
                "expires_in": 3600,
                "refresh_token": GOG_REFRESH,
                "user_id": "fake",
            },
        )
    if host == "api.gog.com" and path == "/products":
        wanted = set(params.get("ids", "").split(","))
        return httpx.Response(
            200, json=[p for p in load_fixture("gog_products.json") if str(p["id"]) in wanted]
        )
    if request.headers.get("authorization") != f"Bearer {GOG_ACCESS}":
        return httpx.Response(401, json={"error": "invalid_token"})
    if path == "/user/data/games":
        return httpx.Response(200, json=load_fixture("gog_owned.json"))
    if path == "/user/wishlist.json":
        return httpx.Response(200, json=load_fixture("gog_wishlist.json"))
    return httpx.Response(404)


# Made-up PlayStation and Xbox logins. None of these are real.
PSN_NPSSO = "FakeNpssoValueForTestsOnly000000000000000000000000000000000000AB"
PSN_AUTH_CODE = "v3.FAKECODE"
PSN_ACCESS = "fake-psn-access-token"
PSN_ACCESS_2 = "fake-psn-access-token-renewed"
PSN_REFRESH = "fake-psn-refresh-token"
XBOX_CODE = "M.C000_FAKE.2.U.00000000-0000-0000-0000-000000000000"
XBOX_ACCESS = "fake-ms-access-token"
XBOX_REFRESH = "fake-ms-refresh-token"
XBOX_USER_TOKEN = "fake-xbl-user-token"
XBOX_XSTS = "fake-xsts-token"
XBOX_UHS = "1234567890"
XBOX_XUID = "2535400000000000"
XBOX_USER_CODE = "FAKE1234"
XBOX_DEVICE_CODE = "fake-device-code"
CONSOLE = {
    "xbox_device": "ok",
    "psn_hash_changed": False,
    "xsts_error": 0,
    "psn_requests": [],
    "psn_played_broken": False,
    "psn_addons_broken": False,
}


def psn_handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    CONSOLE["psn_requests"].append(str(request.url))
    if host == "ca.account.sony.com" and path.endswith("/authorize"):
        if request.headers.get("cookie") != f"npsso={PSN_NPSSO}":
            return httpx.Response(
                302, headers={"location": "com.scee.psxandroid.scecompcall://redirect/?error=login_required"}
            )
        return httpx.Response(
            302,
            headers={
                "location": f"com.scee.psxandroid.scecompcall://redirect/?code={PSN_AUTH_CODE}&cid=fake"
            },
        )
    if host == "ca.account.sony.com" and path.endswith("/token"):
        if not request.headers.get("authorization", "").startswith("Basic "):
            return httpx.Response(401, json={"error": "invalid_client"})
        form = dict(httpx.QueryParams(request.content.decode()))
        if form.get("grant_type") == "authorization_code" and form.get("code") == PSN_AUTH_CODE:
            access = PSN_ACCESS
        elif form.get("grant_type") == "refresh_token" and form.get("refresh_token") == PSN_REFRESH:
            access = PSN_ACCESS_2
        else:
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(
            200,
            json={
                "access_token": access,
                "expires_in": 3599,
                "refresh_token": PSN_REFRESH,
                "refresh_token_expires_in": 5183999,
                "id_token": "fake-id-token",
                "token_type": "bearer",
            },
        )
    if host == "m.np.playstation.com" and path == "/api/gamelist/v2/users/me/titles":
        if request.headers.get("authorization") not in (f"Bearer {PSN_ACCESS}", f"Bearer {PSN_ACCESS_2}"):
            return httpx.Response(401, json={"error": {"message": "Invalid token"}})
        if CONSOLE["psn_played_broken"]:
            return httpx.Response(500)
        return httpx.Response(200, json=load_fixture("psn_played.json"))
    if host == "m.np.playstation.com" and path == "/api/entitlement/v2/users/me/internal/entitlements":
        if request.headers.get("authorization") not in (f"Bearer {PSN_ACCESS}", f"Bearer {PSN_ACCESS_2}"):
            return httpx.Response(401, json={"error": {"message": "Invalid token"}})
        if CONSOLE["psn_addons_broken"]:
            return httpx.Response(500)
        assert "PS4AC" in request.url.params.get("gameMetaPackageType", "")
        return httpx.Response(200, json=load_fixture("psn_entitlements.json"))
    if host == "web.np.playstation.com":
        if request.headers.get("authorization") not in (f"Bearer {PSN_ACCESS}", f"Bearer {PSN_ACCESS_2}"):
            return httpx.Response(401, json={"error": {"message": "Invalid token"}})
        if CONSOLE["psn_hash_changed"]:
            return httpx.Response(200, json={"errors": [{"message": "PersistedQueryNotFound"}]})
        variables = json.loads(request.url.params.get("variables", "{}"))
        page = 2 if variables.get("start", 0) >= 4 else 1
        return httpx.Response(200, json=load_fixture(f"psn_purchased_page{page}.json"))
    return httpx.Response(404)


def xbox_handler(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host == "login.live.com" and request.url.path == "/oauth20_connect.srf":
        form = dict(httpx.QueryParams(request.content.decode()))
        if form.get("response_type") != "device_code" or not form.get("client_id") or not form.get("scope"):
            return httpx.Response(400, json={"error": "invalid_request", "error_description": "Bad request."})
        return httpx.Response(
            200,
            json={
                "user_code": XBOX_USER_CODE,
                "device_code": XBOX_DEVICE_CODE,
                "verification_uri": "https://www.microsoft.com/link",
                "expires_in": 900,
                "interval": 5,
            },
            headers={"Set-Cookie": "MSPRequ=fake-cookie; path=/; secure"},
        )
    if host == "login.live.com" and request.url.path == "/oauth20_token.srf":
        form = dict(httpx.QueryParams(request.content.decode()))
        if form.get("grant_type") == "urn:ietf:params:oauth:grant-type:device_code":
            CONSOLE.setdefault("xbox_device_cookies", []).append(request.headers.get("cookie", ""))
            state = CONSOLE["xbox_device"]
            if form.get("device_code") != XBOX_DEVICE_CODE or state == "expired":
                return httpx.Response(400, json={"error": "expired_token", "error_description": "Expired."})
            if state in ("authorization_pending", "access_denied"):
                return httpx.Response(400, json={"error": state, "error_description": "Not yet " + state})
            return httpx.Response(
                200,
                json={
                    "access_token": XBOX_ACCESS,
                    "expires_in": 86400,
                    "refresh_token": XBOX_REFRESH,
                    "token_type": "bearer",
                },
            )
        good = (form.get("grant_type") == "authorization_code" and form.get("code") == XBOX_CODE) or (
            form.get("grant_type") == "refresh_token" and form.get("refresh_token") == XBOX_REFRESH
        )
        if form.get("grant_type") == "refresh_token" and "xbox_refresh_forms" in CONSOLE:
            CONSOLE["xbox_refresh_forms"].append(form)
        if not good or not form.get("client_id"):
            return httpx.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": "The provided value for the 'code' parameter is not valid.",
                },
            )
        return httpx.Response(
            200,
            json={
                "access_token": XBOX_ACCESS,
                "expires_in": 3600,
                "refresh_token": XBOX_REFRESH,
                "user_id": "fake",
                "token_type": "bearer",
            },
        )
    if host == "user.auth.xboxlive.com":
        body = json.loads(request.content)
        if body["Properties"]["RpsTicket"] not in (f"t={XBOX_ACCESS}", f"d={XBOX_ACCESS}"):
            return httpx.Response(400)
        return httpx.Response(
            200, json={"Token": XBOX_USER_TOKEN, "DisplayClaims": {"xui": [{"uhs": XBOX_UHS}]}}
        )
    if host == "xsts.auth.xboxlive.com":
        body = json.loads(request.content)
        if CONSOLE["xsts_error"]:
            return httpx.Response(401, json={"Identity": "0", "XErr": CONSOLE["xsts_error"], "Message": ""})
        if body["Properties"]["UserTokens"] != [XBOX_USER_TOKEN]:
            return httpx.Response(401, json={"XErr": 2148916234})
        return httpx.Response(
            200,
            json={
                "Token": XBOX_XSTS,
                "DisplayClaims": {"xui": [{"uhs": XBOX_UHS, "xid": XBOX_XUID, "gtg": "Fictional Player"}]},
            },
        )
    if host == "titlehub.xboxlive.com":
        if request.headers.get("authorization") != f"XBL3.0 x={XBOX_UHS};{XBOX_XSTS}":
            return httpx.Response(401)
        if f"xuid({XBOX_XUID})" not in request.url.path:
            return httpx.Response(403)
        return httpx.Response(200, json=load_fixture("xbox_titlehub.json"))
    return httpx.Response(404)


def picture(width: int = 1200, height: int = 1800, fmt: str = "JPEG") -> bytes:
    """A made-up picture: a flat colour."""
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), (40, 90, 160)).save(out, fmt)
    return out.getvalue()


PICTURE_REQUESTS: list[str] = []


def picture_handler(request: httpx.Request) -> httpx.Response:
    """Store and IGDB picture hosts. A path with 'missing' or a Steam logo for
    the wishlisted game is not there, as happens for real."""
    url = str(request.url)
    PICTURE_REQUESTS.append(url)
    if "rm_profile" in request.headers.get("cookie", ""):
        return httpx.Response(400, text="RetroManager's sign-in cookie went to another host")
    if "missing" in url or url.endswith("/910010/logo.png"):
        return httpx.Response(404, text="Not found")
    if "hero" in url or "_bg" in url or "-bg" in url:
        return httpx.Response(200, content=picture(3840, 1240), headers={"content-type": "image/jpeg"})
    if url.endswith(".png"):
        return httpx.Response(200, content=picture(640, 360, "PNG"), headers={"content-type": "image/png"})
    return httpx.Response(200, content=picture(), headers={"content-type": "image/jpeg"})


PICTURE_HOSTS = (
    "www.nintendo.com",
    "cdn2.steamgriddb.com",
    "shared.akamai.steamstatic.com",
    "images.gog-statics.com",
    "images.igdb.com",
    "cdn1.epicgames.com",
    "image.api.playstation.com",
    "store-images.s-microsoft.com",
)


NINTENDO_SEARCHES: list[str] = []
SGDB_REQUESTS: list[str] = []
SGDB_KEY = "FAKE-sgdb-key-0000"
SGDB_GAMES = {"Starfall Drift": 501, "Quiet Meridian": 502, "Quiet Meridian 2": 503}


def sgdb_handler(request: httpx.Request) -> httpx.Response:
    """Mimics SteamGridDB's API v2. Game 501 is Steam app 910001."""
    path = request.url.path.removeprefix("/api/v2/")
    SGDB_REQUESTS.append(path)
    if request.headers.get("authorization") != f"Bearer {SGDB_KEY}":
        return httpx.Response(401, json={"success": False, "errors": ["Authentication Required"]})
    if path.startswith("search/autocomplete/"):
        term = path.rsplit("/", 1)[1].replace("%20", " ").lower()
        hits = [
            {"id": i, "name": n, "release_date": 1577836800}
            for n, i in SGDB_GAMES.items()
            if term in n.lower()
        ]
        return httpx.Response(200, json={"success": True, "data": hits})
    if path == "games/steam/910001":
        return httpx.Response(200, json={"success": True, "data": {"id": 501, "name": "Starfall Drift"}})
    if path.startswith("games/steam/"):
        return httpx.Response(404, json={"success": False, "errors": ["Game not found"]})
    kind, _, game = path.split("/")[:3]
    url = f"https://cdn2.steamgriddb.com/{kind}/fake-{game}-{kind}." + ("png" if kind == "logos" else "jpg")
    return httpx.Response(200, json={"success": True, "data": [{"id": 1, "url": url}]})


def igdb_handler(request: httpx.Request) -> httpx.Response:
    query = request.content.decode()
    games = [
        {
            "id": 71,
            "name": "Quiet Meridian",
            "first_release_date": 1262304000,
            "cover": {"image_id": "qm-cover"},
        },
        {
            "id": 72,
            "name": "Quiet Meridian: Lost Shore",
            "artworks": [{"image_id": "qm2-art"}],
            "cover": {"image_id": "qm2-cover"},
        },
    ]
    if "where id = 72" in query:
        return httpx.Response(200, json=[games[1]])
    if "search" in query:
        return httpx.Response(200, json=games)
    return httpx.Response(200, json=[])


# Fake servers a test module adds for its own hosts, {host: handler}.
EXTRA_HANDLERS: dict = {}


def mock_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host in EXTRA_HANDLERS:
            return EXTRA_HANDLERS[request.url.host](request)
        if request.url.host in PICTURE_HOSTS:
            return picture_handler(request)
        if request.url.host == "store.steampowered.com" and request.url.path == "/api/appdetails":
            appid = request.url.params.get("appids")
            details = load_fixture("steam_appdetails.json")
            return httpx.Response(200, json={appid: details.get(appid, {"success": False})})
        if request.url.host == "api.gog.com" and request.url.path.startswith("/v2/games/"):
            if request.url.path.endswith("/1001"):
                return httpx.Response(200, json=load_fixture("gog_v2_game.json"))
            return httpx.Response(404, json={})
        if request.url.host == "api.steampowered.com":
            return steam_handler(request)
        if request.url.host.endswith("epicgames.com"):
            return epic_handler(request)
        if request.url.host.endswith("gog.com"):
            return gog_handler(request)
        if request.url.host in ("ca.account.sony.com", "web.np.playstation.com", "m.np.playstation.com"):
            return psn_handler(request)
        if request.url.host in (
            "login.live.com",
            "user.auth.xboxlive.com",
            "xsts.auth.xboxlive.com",
            "titlehub.xboxlive.com",
        ):
            return xbox_handler(request)
        if request.url.host in ("retromanager.test", "retromanager.lan"):
            return retro_handler(request)
        if request.url.host == "searching.nintendo-europe.com":
            NINTENDO_SEARCHES.append(request.url.params.get("q"))
            if request.url.params.get("q") == "Lantern Tide":
                return httpx.Response(200, json=load_fixture("nintendo_search.json"))
            return httpx.Response(200, json={"response": {"numFound": 0, "docs": []}})
        if request.url.host == "www.steamgriddb.com":
            return sgdb_handler(request)
        if request.url.host == "id.twitch.tv":
            return httpx.Response(200, json={"access_token": "fake-igdb-token", "expires_in": 3600})
        if request.url.host == "api.igdb.com":
            return igdb_handler(request)
        if request.url.host == "webpage.test":
            return httpx.Response(
                200,
                text="<!doctype html><title>Some other app</title>",
                headers={"content-type": "text/html; charset=utf-8"},
            )
        if request.url.host == "redirect.test":
            return httpx.Response(302, headers={"location": "https://redirect.test/login"})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def reset_broken():
    for k in BROKEN:
        BROKEN[k] = False
    CONSOLE.update(
        xbox_device="ok",
        psn_hash_changed=False,
        xsts_error=0,
        psn_requests=[],
        psn_played_broken=False,
        psn_addons_broken=False,
    )
    CONSOLE.pop("xbox_refresh_forms", None)
    CONSOLE.pop("xbox_device_cookies", None)
    PICTURE_REQUESTS.clear()
    RETRO_MEDIA.clear()
    NINTENDO_SEARCHES.clear()
    SGDB_REQUESTS.clear()
    yield


def public_resolver(host: str, port: int) -> list[str]:
    """Every test host counts as on the internet, except ones named *.lan."""
    home = "192.168.1.20"  # personal-data: allow (made-up test address)
    internet = "93.184.216.34"  # personal-data: allow (example.com's public address)
    return [home] if host.endswith(".lan") else [internet]


@pytest.fixture
def env(tmp_path):
    return {
        "GM_DB_PATH": ":memory:",
        "GM_DATA_DIR": str(tmp_path / "data"),
        "GM_SCHEDULER": "off",
        "STEAM_API_KEY": FAKE_SECRET,
        "STEAM_ACCOUNT_ID": FAKE_ACCOUNT,
        "RETROMANAGER_URL": "http://retromanager.test",
        "RETROMANAGER_PROFILE": FAKE_PROFILE,
    }


@pytest.fixture
def service(env):
    cfg = load_config(env)
    svc = SyncService(cfg, Database(":memory:"), client_factory=mock_client)
    svc.art.resolver = public_resolver
    svc.art.sleep = lambda seconds: None
    svc.protondb.sleep = lambda seconds: None
    return svc


@pytest.fixture
def client(service):
    app = create_app(service.config, service)
    service.run_in_background = lambda fn: fn()  # run syncs inline in tests
    with TestClient(app) as c:
        yield c
