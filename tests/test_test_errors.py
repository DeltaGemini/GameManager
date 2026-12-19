"""A connection test that fails in a way nobody planned for must show a message
in Settings, not "Internal Server Error", and leave the traceback in the log."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from gamemanager.art.steamgriddb import KEY_NAME as SGDB_KEY_NAME
from gamemanager.importers import IMPORTERS

from .conftest import FAKE_SECRET

BROWSER = {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}


def boom(*args, **kwargs):
    raise TypeError("made-up failure")


@pytest.fixture
def quiet_client(client):
    """The same app, but a server error comes back as a response, as in the browser."""
    return TestClient(client.app, raise_server_exceptions=False, headers=BROWSER)


@pytest.mark.parametrize("key", list(IMPORTERS))
def test_connection_test_never_500s(quiet_client, monkeypatch, caplog, key):
    monkeypatch.setattr(IMPORTERS[key], "test", boom)
    with caplog.at_level(logging.ERROR, logger="gamemanager.sync"):
        r = quiet_client.post(f"/settings/test/{key}", follow_redirects=False)
    assert r.status_code == 303
    assert f"i={key}" in r.headers["location"] and "test=err" in r.headers["location"]
    page = quiet_client.get(r.headers["location"]).text
    assert "Unexpected error (TypeError)" in page
    assert "made-up failure" not in page  # details stay in the log
    assert any(rec.exc_info for rec in caplog.records)
    assert "made-up failure" in caplog.text


def test_save_and_test_never_500s(quiet_client, monkeypatch):
    monkeypatch.setattr(IMPORTERS["steam"], "test", boom)
    r = quiet_client.post(
        "/settings/connector/steam",
        data={"STEAM_API_KEY": FAKE_SECRET, "action": "test"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "test=err" in r.headers["location"]
    assert "Unexpected error (TypeError)" in quiet_client.get(r.headers["location"]).text


def test_steam_bad_answer_shape(quiet_client, monkeypatch):
    """Steam answering 200 with JSON that isn't an object."""
    from gamemanager.importers import steam

    class Resp:
        status_code = 200

        @staticmethod
        def json():
            return ["not", "an", "object"]

    class Client:
        @staticmethod
        def get(*args, **kwargs):
            return Resp()

    monkeypatch.setattr(steam.SteamImporter, "client", property(lambda self: Client()))
    r = quiet_client.post("/settings/test/steam", follow_redirects=False)
    assert r.status_code == 303 and "test=err" in r.headers["location"]
    assert "can&#39;t read" in quiet_client.get(r.headers["location"]).text


def test_meta_test_never_500s(quiet_client, monkeypatch):
    from gamemanager.metadata.igdb import IGDBClient

    monkeypatch.setattr(IGDBClient, "test", boom)
    r = quiet_client.post("/settings/test/meta", follow_redirects=False)
    assert r.status_code == 303 and "test=err" in r.headers["location"]


def test_any_settings_form_error_goes_back_to_settings(quiet_client, monkeypatch):
    service = quiet_client.app.state.service
    monkeypatch.setattr(service.art, "refresh", boom)
    r = quiet_client.post("/settings/art/refresh", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/settings?") and "i=art" in r.headers["location"]
    assert "Unexpected error (TypeError)" in quiet_client.get(r.headers["location"]).text


def test_other_errors_say_where_to_look(quiet_client, monkeypatch):
    service = quiet_client.app.state.service
    monkeypatch.setattr(service.library, "all_games", boom)
    r = quiet_client.get("/")
    assert r.status_code == 500
    assert "container log" in r.text


def test_key_tests_never_500(quiet_client, monkeypatch):
    service = quiet_client.app.state.service
    monkeypatch.setattr(service.art, "test_sgdb", boom)
    monkeypatch.setattr(service.prices, "test_itad", boom)
    for path, field in (("/settings/art/key", SGDB_KEY_NAME), ("/settings/prices/key", "ITAD_API_KEY")):
        r = quiet_client.post(path, data={field: FAKE_SECRET, "action": "test"}, follow_redirects=False)
        assert r.status_code == 303 and "test=err" in r.headers["location"], path
        assert "Unexpected error (TypeError)" in quiet_client.get(r.headers["location"]).text, path


def test_steam_delisted_apps_in_store_items(monkeypatch):
    """Steam answers GetItems for an app it no longer lists with appid 0 and a
    plain number in ``id`` (seen on a real library). One of those must not
    break the test or the sync."""
    import httpx

    from gamemanager.config import Config
    from gamemanager.importers.steam import SteamImporter, store_item_appid

    from .conftest import FAKE_ACCOUNT, steam_handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/GetItems/v1/"):
            real = steam_handler(request).json()
            real["response"]["store_items"] += [
                {"item_type": 0, "id": 910099, "success": 15, "visible": False, "name": "", "appid": 0},
                {"item_type": 0, "id": {"appid": 910098}, "success": 1, "name": "Old Shape"},
                7,
                None,
            ]
            return httpx.Response(200, json=real)
        return steam_handler(request)

    cfg = Config(env={"STEAM_API_KEY": FAKE_SECRET, "STEAM_ACCOUNT_ID": FAKE_ACCOUNT})
    imp = SteamImporter(cfg, httpx.Client(transport=httpx.MockTransport(handler)))
    assert imp.test().startswith("Connection works.")
    assert store_item_appid({"appid": 0, "id": 910099}) == "910099"
    assert store_item_appid({"id": {"appid": 5}}) == "5"
    assert store_item_appid({"appid": 0, "id": 0}) is None
    assert store_item_appid(3) is None
