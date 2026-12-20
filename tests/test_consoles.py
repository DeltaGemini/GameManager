"""PlayStation and Xbox: sign-in from Settings, token keeping and importing.
Every game, code and token here is made up."""

import json
import logging
import time
from pathlib import Path

import pytest

from gamemanager.importers.base import ImporterError, ImportOptions
from gamemanager.importers.login import extract_code
from gamemanager.importers.xbox import safe_reason, title_images, tokens_from_address

from . import conftest
from .conftest import (
    PSN_ACCESS,
    PSN_ACCESS_2,
    PSN_AUTH_CODE,
    PSN_NPSSO,
    PSN_REFRESH,
    XBOX_ACCESS,
    XBOX_CODE,
    XBOX_REFRESH,
    XBOX_USER_TOKEN,
    XBOX_XSTS,
)

SECRETS = [
    PSN_NPSSO,
    PSN_AUTH_CODE,
    PSN_ACCESS,
    PSN_ACCESS_2,
    PSN_REFRESH,
    XBOX_CODE,
    XBOX_ACCESS,
    XBOX_REFRESH,
    XBOX_USER_TOKEN,
    XBOX_XSTS,
]


def token_file(service, key: str) -> Path:
    return Path(service.config.data_dir) / "tokens" / f"{key}.json"


def connect_psn(client, paste=None):
    paste = paste if paste is not None else json.dumps({"npsso": PSN_NPSSO})
    return client.post("/settings/connect/psn", data={"code": paste}, follow_redirects=True)


def token_address(access=XBOX_ACCESS, refresh=XBOX_REFRESH):
    # What the Xbox app's client lands on: tokens after #, not a code.
    url = (
        "https://login.live.com/oauth20_desktop.srf?lc=2057#access_token="
        f"{access}&token_type=bearer&expires_in=86400"
        "&scope=service::user.auth.xboxlive.com::MBI_SSL"
    )
    if refresh:
        url += f"&refresh_token={refresh}"
    return url + "&user_id=fake"


def connect_xbox(client, url=None):
    url = url or token_address()
    return client.post("/settings/connect/xbox", data={"code": url}, follow_redirects=True)


def by_title(service):
    return {g.title: g for g in service.library.all_games()}


def expire(service, key):
    path = token_file(service, key)
    stored = json.loads(path.read_text())
    stored["expires_at"] = time.time() - 10
    path.write_text(json.dumps(stored))
    return path


# ------------------------------------------------------------- PlayStation
@pytest.mark.parametrize(
    "paste", [PSN_NPSSO, f'{{"npsso":"{PSN_NPSSO}"}}', f' {{ "npsso" : "{PSN_NPSSO}" }}\n']
)
def test_extract_npsso(paste):
    assert extract_code(paste, "npsso") == PSN_NPSSO


def test_psn_settings_offer_sign_in(client):
    page = client.get("/settings?i=psn").text
    assert "Open playstation.com" in page
    assert "ca.account.sony.com/api/v1/ssocookie" in page
    assert "MISSING" in page and "Unofficial" in page
    assert "PLANNED" not in page


def test_psn_connect_and_sync(client, service):
    r = connect_psn(client)
    assert "Connected to PlayStation" in r.text
    stored = json.loads(token_file(service, "psn").read_text())
    assert stored["access_token"] == PSN_ACCESS and stored["refresh_token"] == PSN_REFRESH
    assert stored["refresh_expires_at"] > time.time() + 86400 * 50
    assert PSN_NPSSO not in json.dumps(stored)  # the NPSSO is not kept
    assert "id_token" not in stored

    games = by_title(service)
    # The PS Plus game is left out; PS4 and PS5 versions are one game.
    assert set(games) == {"Hollow Lantern", "Tidebreaker Saga", "Ember Rally", "Velvet Orbit"}
    lantern = games["Hollow Lantern"]
    assert len(lantern.entries) == 1
    entry = lantern.entries[0]
    assert entry["store_url"] == "https://store.playstation.com/concept/10000001"
    assert entry["platform"] == "PS5, PS4"
    assert games["Velvet Orbit"].entries[0]["store_url"].startswith("https://store.playstation.com/product/")
    state = service.state("psn")
    assert state["status"] == "ok" and "1 PS Plus games were left out" in state["message"]
    page = client.get("/settings?i=psn").text
    assert "Disconnect" in page and "Open playstation.com" not in page


def test_psn_merges_with_steam(client, service):
    client.post("/sync/steam")
    connect_psn(client)
    assert set(by_title(service)["Hollow Lantern"].owned_sources) == {"steam", "psn"}


def test_psn_bad_npsso(client, service):
    r = connect_psn(client, "A" * 64)
    assert "didn" in r.text and "accept that NPSSO" in r.text
    assert not token_file(service, "psn").exists()
    r = connect_psn(client, "not an npsso at all")
    assert "look like a PlayStation NPSSO" in r.text


def test_psn_refreshes_expired_token(client, service):
    connect_psn(client)
    path = expire(service, "psn")
    ok, _ = service.sync("psn")
    assert ok
    assert json.loads(path.read_text())["access_token"] == PSN_ACCESS_2


def test_psn_lapsed_login_is_explained(client, service):
    connect_psn(client)
    path = token_file(service, "psn")
    stored = json.loads(path.read_text())
    stored.update(expires_at=time.time() - 10, refresh_expires_at=time.time() - 10)
    path.write_text(json.dumps(stored))
    ok, msg = service.sync("psn")
    assert not ok and "connect again" in msg
    assert "EXPIRED OR REJECTED" in client.get("/settings?i=psn").text


def test_psn_changed_website_is_explained(client, service):
    connect_psn(client)
    conftest.CONSOLE["psn_hash_changed"] = True
    ok, msg = service.sync("psn")
    assert not ok and "PlayStation changed its website" in msg
    assert "Hollow Lantern" in by_title(service)  # games stay meanwhile


def test_psn_test_connection(client, service):
    connect_psn(client)
    assert "Connection works" in service.importer("psn").test()


# -------------------------------------------------------------------- Xbox
def test_xbox_settings_offer_sign_in(client):
    page = client.get("/settings?i=xbox").text
    assert "Open Microsoft sign-in" in page
    assert "https://login.live.com/oauth20_authorize.srf?client_id=000000004C12AE6F" in page
    assert "response_type=token" in page and "response_type=code" not in page
    assert "access_token=" in page
    assert "Include Game Pass games" in page
    assert "title history" in page


def test_xbox_connect_and_sync(client, service):
    r = connect_xbox(client)
    assert "Connected to Xbox" in r.text
    stored = json.loads(token_file(service, "xbox").read_text())
    assert stored["access_token"] == XBOX_ACCESS
    assert XBOX_XSTS not in json.dumps(stored) and XBOX_USER_TOKEN not in json.dumps(stored)

    games = by_title(service)
    # Apps, phone-only titles and Game Pass games are left out.
    assert set(games) == {"Skyline Sprint: Definitive Edition", "Granite Run", "Arcade Classic 360"}
    sprint = games["Skyline Sprint: Definitive Edition"]
    entry = sprint.entries[0]
    assert entry["store_url"] == "https://www.microsoft.com/store/productId/9ABCDEFGHJ01"
    assert entry["platform"] == "Xbox Series X|S, Xbox One"
    assert sprint.developer == "Fictional Studio" and sprint.year == 2021
    arcade = games["Arcade Classic 360"].entries[0]
    assert arcade["store_url"].startswith(
        "https://www.xbox.com/search/results/games?q=Arcade%20Classic%20360"
    )
    assert "1 Game Pass games were left out" in service.state("xbox")["message"]


def test_xbox_game_pass_can_be_included(client, service):
    connect_xbox(client)
    client.post("/settings/integration/xbox", data={"enabled": "1", "game_pass": "1"})
    assert service.settings.integration("xbox", {"game_pass": False})["game_pass"] is True
    page = client.get("/settings?i=xbox").text
    assert 'name="game_pass" value="1" checked' in page
    ok, _ = service.sync("xbox")
    assert ok and "Nimbus Tactics" in by_title(service)
    client.post("/settings/integration/xbox", data={"enabled": "1"})
    service.sync("xbox")
    assert "Nimbus Tactics" not in by_title(service)


def test_xbox_merges_with_steam(client, service):
    client.post("/sync/steam")
    connect_xbox(client)
    sprint = by_title(service)["Skyline Sprint: Definitive Edition"]
    assert set(sprint.owned_sources) == {"steam", "xbox"}


def test_xbox_bad_code_shows_microsofts_reason(client, service, caplog):
    caplog.set_level(logging.WARNING)
    r = client.post(
        "/settings/connect/xbox",
        data={"code": "https://login.live.com/oauth20_desktop.srf?code=M.WRONG-CODE"},
        follow_redirects=True,
    )
    assert "accept that code" in r.text
    assert "invalid_grant" in r.text and "is not valid" in r.text
    assert "invalid_grant" in caplog.text and "M.WRONG-CODE" not in caplog.text
    assert not token_file(service, "xbox").exists()


def test_xbox_code_address_still_works(client, service):
    r = connect_xbox(client, f"https://login.live.com/oauth20_desktop.srf?code={XBOX_CODE}&lc=2057")
    assert "Connected to Xbox" in r.text
    assert json.loads(token_file(service, "xbox").read_text())["refresh_token"] == XBOX_REFRESH


def test_xbox_token_refused_by_xbox_live_keeps_old_login(client, service, caplog):
    caplog.set_level(logging.WARNING)
    connect_xbox(client)
    r = connect_xbox(client, token_address(access="fake-wrong-access"))
    assert "Xbox Live refused" in r.text and "Connected to Xbox" not in r.text
    assert json.loads(token_file(service, "xbox").read_text())["access_token"] == XBOX_ACCESS
    assert "fake-wrong-access" not in caplog.text and "Connecting xbox failed" in caplog.text


def test_xbox_without_refresh_token_warns(client, service):
    r = connect_xbox(client, token_address(refresh=None))
    assert "Connected to Xbox" in r.text and "connect again in about a day" in r.text


def test_xbox_sign_in_error_address(client, service):
    r = connect_xbox(
        client,
        "https://login.live.com/oauth20_desktop.srf?error=access_denied"
        "&error_description=The+user+has+denied+access.&lc=2057",
    )
    assert "access_denied" in r.text and "denied access" in r.text
    assert not token_file(service, "xbox").exists()


def test_xbox_truncated_address(client, service):
    r = connect_xbox(client, "https://login.live.com/oauth20_desktop.srf?lc=2057")
    assert "doesn&#39;t look like" in r.text or "doesn't look like" in r.text


def test_tokens_from_address_keeps_token_characters():
    found = tokens_from_address(
        "https://login.live.com/oauth20_desktop.srf?lc=1#access_token=EwA%2bab+c%2Fd%3d&expires_in=60"
        "&refresh_token=M.R3_BAY.x%21y*z%24"
    )
    assert found == {"access_token": "EwA+ab+c/d=", "expires_in": "60", "refresh_token": "M.R3_BAY.x!y*z$"}
    # Some browsers or copy tools turn the # into ?
    assert tokens_from_address("oauth20_desktop.srf?access_token=abc&expires_in=5")["access_token"] == "abc"
    assert tokens_from_address("https://login.live.com/oauth20_desktop.srf?code=x") is None


def test_safe_reason_removes_tokens():
    reason = safe_reason(
        {"error": "invalid_grant", "error_description": "bad M.C000_FAKE.2.U.000000000000000000"}, 400
    )
    assert reason == "invalid_grant: bad [removed]"
    assert safe_reason(None, 502) == "HTTP 502"


def test_xbox_refresh_sends_no_redirect_uri(client, service):
    connect_xbox(client)
    expire(service, "xbox")
    conftest.CONSOLE["xbox_refresh_forms"] = []
    ok, _ = service.sync("xbox")
    assert ok
    forms = conftest.CONSOLE["xbox_refresh_forms"]
    assert forms and all("redirect_uri" not in f for f in forms)


def test_xbox_refreshes_expired_token(client, service):
    connect_xbox(client)
    expire(service, "xbox")
    ok, _ = service.sync("xbox")
    assert ok


def test_xbox_profile_problems_are_explained(client, service):
    connect_xbox(client)
    conftest.CONSOLE["xsts_error"] = 2148916233
    ok, msg = service.sync("xbox")
    assert not ok and "no Xbox profile" in msg
    assert service.state("xbox")["status"] == "auth_error"


def test_xbox_not_connected(service):
    with pytest.raises(ImporterError) as exc:
        service.importer("xbox").fetch(ImportOptions())
    assert exc.value.auth and "Not connected" in str(exc.value)


def test_xbox_own_app_uses_entra_scope(service):
    service.config.env["XBOX_CLIENT_ID"] = "00000000-0000-0000-0000-000000000001"
    url = service.importer("xbox").login_url()
    assert "XboxLive.signin" in url and "MBI_SSL" not in url
    assert "response_type=code" in url


def test_title_images():
    images = title_images(
        [
            {"type": "BoxArt", "url": "http://store-images.s-microsoft.com/a"},
            {"type": "Logo", "url": "//store-images.s-microsoft.com/b"},
            {"type": "Screenshot", "url": "https://store-images.s-microsoft.com/c"},
            {"type": "Poster", "url": "ftp://nope"},
        ]
    )
    assert images == {
        "cover": "https://store-images.s-microsoft.com/a",
        "logo": "https://store-images.s-microsoft.com/b",
        "screenshot_1": "https://store-images.s-microsoft.com/c",
    }


# ------------------------------------------------------------------ shared
def test_console_tokens_never_shown_or_logged(client, service, caplog):
    caplog.set_level(logging.DEBUG)
    connect_psn(client)
    connect_xbox(client)
    pages = "".join(client.get(u).text for u in ("/settings?i=psn", "/settings?i=xbox", "/sync", "/"))
    for secret in SECRETS:
        assert secret not in pages
        assert secret not in caplog.text
    db_dump = "\n".join(service.db._conn.iterdump())
    for secret in SECRETS:
        assert secret not in db_dump
