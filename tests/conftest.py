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


def retro_handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("authorization") != f"Bearer {FAKE_SECRET}":
        return httpx.Response(401)
    return httpx.Response(200, json=load_fixture("retromanager_games.json"))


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
        "RETROMANAGER_TOKEN": FAKE_SECRET,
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
