"""Shared fixtures. All data in tests is made up."""

from __future__ import annotations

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


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


def steam_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.url.params.get("key") != FAKE_SECRET:
        return httpx.Response(403)
    if path.endswith("/GetOwnedGames/v1/"):
        return httpx.Response(200, json=load_fixture("steam_owned.json"))
    if path.endswith("/GetWishlist/v1/"):
        return httpx.Response(200, json=load_fixture("steam_wishlist.json"))
    if path.endswith("/GetItems/v1/"):
        return httpx.Response(200, json=load_fixture("steam_store_items.json"))
    return httpx.Response(404)


# A made-up RetroManager. RETRO_LOGIN["on"] switches its profile login on, like
# RetroManager's own: /api/ reads need the rm_profile cookie, a player signs in
# without a PIN and an admin needs one.
RETRO_LOGIN = {"on": False}
RETRO_PROFILES = {"Player One": None, "Admin": "4242"}
RETRO_COOKIE = "FAKE-signed-profile-cookie"


def retro_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/api/accounts/login" and request.method == "POST":
        body = json.loads(request.content or b"{}")
        if body.get("profile") not in RETRO_PROFILES:
            return httpx.Response(404, json={"success": False, "error": "Unknown profile"})
        pin = RETRO_PROFILES[body["profile"]]
        if pin and body.get("pin") != pin:
            return httpx.Response(403, json={"success": False, "pin_needed": True})
        return httpx.Response(
            200, json={"success": True}, headers={"Set-Cookie": f"rm_profile={RETRO_COOKIE}; HttpOnly"}
        )
    if RETRO_LOGIN["on"] and f"rm_profile={RETRO_COOKIE}" not in request.headers.get("cookie", ""):
        return httpx.Response(401, json={"success": False, "error": "Sign in first.", "sign_in": True})
    if path == "/api/shelf" and request.method == "GET":
        return httpx.Response(200, json=load_fixture("retromanager_shelf.json"))
    return httpx.Response(404)


def mock_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.steampowered.com":
            return steam_handler(request)
        if request.url.host == "retromanager.test":
            return retro_handler(request)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def env():
    return {
        "GM_DB_PATH": ":memory:",
        "GM_SCHEDULER": "off",
        "STEAM_API_KEY": FAKE_SECRET,
        "STEAM_ACCOUNT_ID": FAKE_ACCOUNT,
        "RETROMANAGER_URL": "http://retromanager.test",
    }


@pytest.fixture(autouse=True)
def _retro_login_off():
    RETRO_LOGIN["on"] = False
    yield
    RETRO_LOGIN["on"] = False


@pytest.fixture
def service(env):
    cfg = load_config(env)
    return SyncService(cfg, Database(":memory:"), client_factory=mock_client)


@pytest.fixture
def client(service):
    app = create_app(service.config, service)
    service.run_in_background = lambda fn: fn()  # run syncs inline in tests
    with TestClient(app) as c:
        yield c
