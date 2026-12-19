"""Epic and GOG: one-time sign-in from Settings, token keeping and importing.
Every game, code and token here is made up."""

import json
import logging
import os
import stat
import time
from pathlib import Path

import pytest

from gamemanager.importers.base import ImporterError, ImportOptions
from gamemanager.importers.gog import guess_parent
from gamemanager.importers.login import extract_code

from . import conftest
from .conftest import (
    EPIC_ACCESS,
    EPIC_ACCESS_2,
    EPIC_CODE,
    EPIC_REFRESH,
    GOG_ACCESS,
    GOG_CODE,
    GOG_REFRESH,
)

SECRETS = [EPIC_CODE, EPIC_ACCESS, EPIC_ACCESS_2, EPIC_REFRESH, GOG_CODE, GOG_ACCESS, GOG_REFRESH]


def token_file(service, key: str) -> Path:
    return Path(service.config.data_dir) / "tokens" / f"{key}.json"


def connect_epic(client):
    paste = json.dumps(
        {"redirectUrl": "https://localhost/launcher/authorized", "authorizationCode": EPIC_CODE}
    )
    return client.post("/settings/connect/epic", data={"code": paste}, follow_redirects=True)


def connect_gog(client):
    url = f"https://embed.gog.com/on_login_success?origin=client&code={GOG_CODE}"
    return client.post("/settings/connect/gog", data={"code": url}, follow_redirects=True)


def by_title(service):
    return {g.title: g for g in service.library.all_games()}


# ------------------------------------------------------------------ codes
@pytest.mark.parametrize(
    "pasted",
    [
        "abcDEF123456",
        "  'abcDEF123456'  ",
        '{"redirectUrl":"https://localhost/x","authorizationCode":"abcDEF123456","sid":null}',
        'warning text "authorizationCode": "abcDEF123456" more',
        "https://embed.gog.com/on_login_success?origin=client&code=abcDEF123456",
        "embed.gog.com/on_login_success?origin=client&code=abcDEF123456",
    ],
)
def test_extract_code(pasted):
    assert extract_code(pasted) == "abcDEF123456"


@pytest.mark.parametrize(
    "pasted", ["", "   ", "has spaces in it", "https://embed.gog.com/no-code", '{"x": 1}']
)
def test_extract_code_rejects(pasted):
    assert extract_code(pasted) is None


def test_guess_parent():
    games = {"1": "Copper Saints", "2": "Copper", "3": "Lumen Harbor"}
    assert guess_parent("Copper Saints - Soundtrack", games) == "1"
    assert guess_parent("Copperfield", games) is None


# ------------------------------------------------------------------- Epic
def test_epic_settings_offer_sign_in(client):
    page = client.get("/settings?i=epic").text
    assert "Open Epic sign-in" in page
    assert "https://www.epicgames.com/id/login?redirectUrl=" in page
    assert "MISSING" in page
    assert "Unofficial" in page


def test_epic_connect_and_sync(client, service):
    r = connect_epic(client)
    assert r.status_code == 200
    assert "Connected to Epic" in r.text
    path = token_file(service, "epic")
    assert path.is_file()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    stored = json.loads(path.read_text())
    assert stored["access_token"] == EPIC_ACCESS
    assert "displayName" not in stored and "account_id" not in stored

    games = by_title(service)
    # Unreal Engine items, private sandboxes, mods and items without details are left out.
    assert set(games) == {"Lumen Harbor", "Hollow Lantern", "Quiet Meridian", "Vessel of Nine"}
    harbor = games["Lumen Harbor"]
    assert harbor.developer == "Tidal Lamp Games"
    dlc = service.library.dlc_for(harbor.id)
    assert [(d["name"], d["owned"]) for d in dlc] == [("Lumen Harbor: Tidewatch", True)]
    assert games["Vessel of Nine"].wishlist_only
    meridian = games["Quiet Meridian"].entries[0]
    assert meridian["store_url"] == "https://store.epicgames.com/p/quiet-meridian"
    assert games["Vessel of Nine"].entries[0]["store_url"] == "https://store.epicgames.com/p/vessel-of-nine"
    assert harbor.entries[0]["store_url"].startswith("https://store.epicgames.com/browse?q=Lumen+Harbor")

    state = service.state("epic")
    assert state["status"] == "ok"
    assert "1 Epic items had no details" in state["message"]

    page = client.get("/settings?i=epic").text
    assert "Disconnect" in page and "Open Epic sign-in" not in page


def test_epic_merges_with_steam(client, service):
    client.post("/sync/steam")
    connect_epic(client)
    lantern = by_title(service)["Hollow Lantern"]
    assert set(lantern.owned_sources) == {"steam", "epic"}


def test_epic_bad_code(client, service):
    r = client.post("/settings/connect/epic", data={"code": "WRONG-CODE-123"}, follow_redirects=True)
    assert "accept that code" in r.text
    assert not token_file(service, "epic").exists()
    r = client.post("/settings/connect/epic", data={"code": "not a code"}, follow_redirects=True)
    assert "look like" in r.text


def test_epic_refreshes_expired_token(client, service):
    connect_epic(client)
    path = token_file(service, "epic")
    stored = json.loads(path.read_text())
    stored["expires_at"] = time.time() - 10
    path.write_text(json.dumps(stored))
    ok, _ = service.sync("epic")
    assert ok
    assert json.loads(path.read_text())["access_token"] == EPIC_ACCESS_2


def test_epic_expired_login_is_explained(client, service):
    connect_epic(client)
    path = token_file(service, "epic")
    stored = json.loads(path.read_text())
    stored["expires_at"] = time.time() - 10
    path.write_text(json.dumps(stored))
    conftest.BROKEN["epic_refresh"] = True
    ok, msg = service.sync("epic")
    assert not ok and "connect again" in msg
    assert service.state("epic")["status"] == "auth_error"
    assert "EXPIRED OR REJECTED" in client.get("/settings?i=epic").text
    assert "Open Epic sign-in" in client.get("/settings?i=epic").text
    assert "Connect again" in client.get("/sync").text


def test_epic_wishlist_failure_keeps_owned_games(client, service):
    conftest.BROKEN["epic_wishlist"] = True
    connect_epic(client)
    assert "Vessel of Nine" not in by_title(service)
    assert "Lumen Harbor" in by_title(service)
    assert "Wishlist skipped" in service.state("epic")["message"]


def test_epic_catalogue_is_cached(client, service):
    connect_epic(client)
    cache = Path(service.config.data_dir) / "cache" / "epic-catalog-v2.json"
    assert "nsharbor:eitem-harbor" in json.loads(cache.read_text())


def test_epic_disconnect(client, service):
    connect_epic(client)
    r = client.post("/settings/disconnect/epic", data={}, follow_redirects=True)
    assert "Disconnected from Epic" in r.text
    assert not token_file(service, "epic").exists()
    assert "Lumen Harbor" in by_title(service)  # games stay unless asked
    connect_epic(client)
    client.post("/settings/disconnect/epic", data={"forget": "1"})
    assert "Lumen Harbor" not in by_title(service)


def test_epic_not_connected(service):
    with pytest.raises(ImporterError) as exc:
        service.importer("epic").fetch(ImportOptions())
    assert exc.value.auth and "Not connected" in str(exc.value)


def test_no_data_folder(client, service):
    service.config.__dict__["data_dir"] = ""  # frozen dataclass; simulate a missing volume
    r = connect_epic(client)
    assert "no data folder" in r.text


# -------------------------------------------------------------------- GOG
def test_gog_connect_and_sync(client, service):
    r = connect_gog(client)
    assert "Connected to GOG" in r.text
    assert json.loads(token_file(service, "gog").read_text())["refresh_token"] == GOG_REFRESH
    games = by_title(service)
    assert set(games) == {"Copper Saints", "Lumen Harbor", "Glass Orchard"}
    saints = games["Copper Saints"]
    assert saints.entries[0]["store_url"] == "https://www.gog.com/en/game/copper_saints"
    # One DLC named by its base game, one found by its title.
    assert sorted(d["name"] for d in service.library.dlc_for(saints.id)) == [
        "Copper Saints - Soundtrack",
        "Copper Saints: Bell Tower",
    ]
    assert games["Glass Orchard"].wishlist_only
    assert "Copper Saints Bundle" not in games
    assert "1 GOG items had no catalogue entry" in service.state("gog")["message"]


def test_gog_and_epic_merge(client, service):
    connect_epic(client)
    connect_gog(client)
    assert set(by_title(service)["Lumen Harbor"].owned_sources) == {"epic", "gog"}


def test_gog_test_connection(client, service):
    connect_gog(client)
    assert service.importer("gog").test() == "Connection works. GOG lists 6 products on the account."


def test_gog_bad_code(client, service):
    r = client.post(
        "/settings/connect/gog",
        data={"code": "https://embed.gog.com/on_login_success?origin=client&code=WRONG-CODE-123"},
        follow_redirects=True,
    )
    assert "accept that code" in r.text
    assert not token_file(service, "gog").exists()


# ----------------------------------------------------------------- safety
def test_tokens_never_shown_or_logged(client, service, caplog):
    caplog.set_level(logging.DEBUG)
    connect_epic(client)
    connect_gog(client)
    client.post("/settings/test/epic")
    client.post("/settings/test/gog")
    pages = ["/", "/sync", "/settings?i=epic", "/settings?i=gog", "/duplicates"]
    for path in pages:
        body = client.get(path).text
        for secret in SECRETS:
            assert secret not in body, (path, secret)
    for secret in SECRETS:
        assert secret not in caplog.text
    dump = "\n".join(
        str(tuple(r))
        for t in ("settings", "integration_state", "entries")
        for r in service.db.query(f"SELECT * FROM {t}")
    )
    for secret in SECRETS:
        assert secret not in dump
