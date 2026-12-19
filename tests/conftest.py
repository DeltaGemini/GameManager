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
    if "missing" in url or url.endswith("/910010/logo.png"):
        return httpx.Response(404, text="Not found")
    if "hero" in url or "_bg" in url or "-bg" in url:
        return httpx.Response(200, content=picture(3840, 1240), headers={"content-type": "image/jpeg"})
    if url.endswith(".png"):
        return httpx.Response(200, content=picture(640, 360, "PNG"), headers={"content-type": "image/png"})
    return httpx.Response(200, content=picture(), headers={"content-type": "image/jpeg"})


PICTURE_HOSTS = (
    "shared.akamai.steamstatic.com",
    "images.gog-statics.com",
    "images.igdb.com",
    "cdn1.epicgames.com",
)


def mock_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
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
        if request.url.host == "retromanager.test":
            return retro_handler(request)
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
    PICTURE_REQUESTS.clear()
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
    return svc


@pytest.fixture
def client(service):
    app = create_app(service.config, service)
    service.run_in_background = lambda fn: fn()  # run syncs inline in tests
    with TestClient(app) as c:
        yield c
