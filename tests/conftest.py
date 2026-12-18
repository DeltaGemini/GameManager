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
FAKE_COOKIE = "signed-test-cookie"


def retro_handler(request: httpx.Request) -> httpx.Response:
    """Mimics RetroManager with login switched on."""
    path = request.url.path
    if path == "/api/accounts/login" and request.method == "POST":
        if json.loads(request.content).get("profile") != FAKE_PROFILE:
            return httpx.Response(404, json={"success": False, "error": "Unknown profile"})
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


def mock_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.steampowered.com":
            return steam_handler(request)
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


@pytest.fixture
def env():
    return {
        "GM_DB_PATH": ":memory:",
        "GM_SCHEDULER": "off",
        "STEAM_API_KEY": FAKE_SECRET,
        "STEAM_ACCOUNT_ID": FAKE_ACCOUNT,
        "RETROMANAGER_URL": "http://retromanager.test",
        "RETROMANAGER_PROFILE": FAKE_PROFILE,
    }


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
