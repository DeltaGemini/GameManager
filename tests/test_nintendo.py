"""Nintendo Account: sign-in from Settings, Virtual Game Cards and play history.
Every game, code, token and account here is made up."""

from __future__ import annotations

import base64
import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from gamemanager.importers.base import ImporterError, ImportOptions
from gamemanager.importers.nintendo import (
    CLIENT_ID,
    PENDING_KEY,
    NintendoImporter,
    country_of,
    is_subscription_app,
    jwt_claims,
    platform_name,
)

from . import conftest

SESSION_CODE = "fake-nintendo-session-token-code"
SESSION_TOKEN = "fake-nintendo-session-token"
ACCESS = "fake-nintendo-access-token"
ACCESS_2 = "fake-nintendo-access-token-renewed"


def fake_jwt(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"eyJhbGciOiJub25lIn0.{body}.fake-signature"


ID_TOKEN = fake_jwt({"sub": "0000000000000000", "country": "GB"})
ID_TOKEN_NO_COUNTRY = fake_jwt({"sub": "0000000000000000"})
SECRETS = [SESSION_CODE, SESSION_TOKEN, ACCESS, ACCESS_2, ID_TOKEN]

CARDS = [
    # Bought and never played.
    {"applicationId": "0100AAAA00000000", "applicationName": "Lantern Tide", "apparentPlatform": "NX",
     "hasReleasedApplication": True, "hasReleasedAddOnContents": False},
    # A Switch 2 game, played.
    {"applicationId": "0400BBBB00000000", "applicationName": "Orbit Gardeners", "apparentPlatform": "OUNCE",
     "hasReleasedApplication": True, "hasReleasedAddOnContents": True},
    # Add-ons only: the game is on a cartridge.
    {"applicationId": "0100CCCC00000000", "applicationName": "Coral Kingdom", "apparentPlatform": "NX",
     "hasReleasedApplication": False, "hasReleasedAddOnContents": True},
]  # fmt: skip
HISTORY = [
    {"titleId": "0400bbbb00000000", "titleName": "Orbit Gardeners", "platform": "BEE",
     "totalPlayedMinutes": 754, "firstPlayedAt": "2026-06-05T10:00:00+09:00",
     "lastPlayedAt": "2026-12-01T21:30:00+09:00"},
    # Played from a cartridge: no card.
    {"titleId": "0100cccc00000000", "titleName": "Coral Kingdom", "platform": "HAC",
     "totalPlayedMinutes": 95, "lastPlayedAt": "2026-11-20T08:00:00+09:00"},
    # A Nintendo Switch Online app: left out.
    {"titleId": "0100dddd00000000", "titleName": "Nintendo Entertainment System - Nintendo Switch Online",
     "platform": "HAC", "totalPlayedMinutes": 30},
]  # fmt: skip

FAKE = {"vgc_broken": False, "no_country": False, "refresh_rejected": False, "requests": []}


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    FAKE["requests"].append(f"{host}{path}")
    if host == "accounts.nintendo.com" and path.endswith("/api/session_token"):
        form = dict(httpx.QueryParams(request.content.decode()))
        if form.get("client_id") != CLIENT_ID or form.get("session_token_code") != SESSION_CODE:
            return httpx.Response(400, json={"error": "invalid_grant"})
        if len(form.get("session_token_code_verifier") or "") < 40:
            return httpx.Response(400, json={"error": "invalid_request"})
        return httpx.Response(200, json={"session_token": SESSION_TOKEN, "code": "fake"})
    if host == "accounts.nintendo.com" and path.endswith("/api/token"):
        body = json.loads(request.content)
        if body.get("session_token") != SESSION_TOKEN or FAKE["refresh_rejected"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        renewed = sum(r.endswith("/api/token") for r in FAKE["requests"]) > 1
        return httpx.Response(
            200,
            json={
                "access_token": ACCESS_2 if renewed else ACCESS,
                "id_token": ID_TOKEN_NO_COUNTRY if FAKE["no_country"] else ID_TOKEN,
                "expires_in": 900,
                "token_type": "Bearer",
            },
        )
    if host == "api.accounts.nintendo.com":
        return httpx.Response(200, json={"country": None if FAKE["no_country"] else "GB"})
    if host == "app-api.znej.nintendo.com":
        if request.headers.get("authorization") not in (f"Bearer {ACCESS}", f"Bearer {ACCESS_2}"):
            return httpx.Response(401, json={"error": "invalid_token"})
        assert request.headers.get("gentry-locale")
        return httpx.Response(
            200, json={"playHistories": HISTORY, "hiddenTitleList": [], "recentPlayHistories": []}
        )
    if host == "wb.lp1.savanna.srv.nintendo.net":
        body = json.loads(request.content)
        if body["variables"]["idToken"] != ID_TOKEN or not request.headers.get(
            "x-nintendo-savanna-client-id"
        ):
            return httpx.Response(401)
        if FAKE["vgc_broken"]:
            return httpx.Response(200, json={"errors": [{"message": "error"}]})
        views = {"offsetInfo": {"total": len(CARDS), "offset": 0}, "views": CARDS}
        return httpx.Response(200, json={"data": {"account": {"vgc": {"vgcViews": views}}}})
    return httpx.Response(404)


HOSTS = (
    "accounts.nintendo.com",
    "api.accounts.nintendo.com",
    "app-api.znej.nintendo.com",
    "wb.lp1.savanna.srv.nintendo.net",
)


@pytest.fixture(autouse=True)
def fake_nintendo():
    FAKE.update(vgc_broken=False, no_country=False, refresh_rejected=False, requests=[])
    conftest.EXTRA_HANDLERS.update(dict.fromkeys(HOSTS, handler))
    yield
    for host in HOSTS:
        conftest.EXTRA_HANDLERS.pop(host, None)


def sign_in_link(client, code=SESSION_CODE) -> str:
    page = client.get("/settings?i=nintendo").text
    start = page.index("https://accounts.nintendo.com/connect/1.0.0/authorize?")
    url = page[start : page.index('"', start)].replace("&amp;", "&")
    state = parse_qs(urlsplit(url).query)["state"][0]
    return f"npf{CLIENT_ID}://auth#session_token_code={code}&state={state}&session_state=fake"


def connect(client, link=None):
    link = link if link is not None else sign_in_link(client)
    return client.post("/settings/connect/nintendo", data={"code": link}, follow_redirects=True)


def by_title(service):
    return {g.title: g for g in service.library.all_games()}


def token_file(service) -> Path:
    return Path(service.config.data_dir) / "tokens" / "nintendo.json"


def test_settings_offer_sign_in(client):
    page = client.get("/settings?i=nintendo").text
    assert "Open Nintendo sign-in" in page and "Select this account" in page
    assert f"npf{CLIENT_ID}" in page and "session_token_code_challenge" in page
    # Reloading Settings keeps the same sign-in, so a sign-in in progress still works.
    first = sign_in_link(client).split("state=")[1]
    assert sign_in_link(client).split("state=")[1] == first


def test_connect_imports_digital_library_and_play_history(client, service):
    link = sign_in_link(client)
    page = connect(client, link).text
    assert "Connected to Nintendo" in page
    stored = json.loads(token_file(service).read_text())
    assert stored["refresh_token"] == SESSION_TOKEN and stored["country"] == "GB"
    assert stored["refresh_expires_at"] > time.time() + 86400 * 700
    assert SESSION_CODE not in json.dumps(stored)
    pending = token_file(service).parent / f"{PENDING_KEY}.json"
    assert not pending.exists() or json.loads(pending.read_text())["state"] not in link  # used once

    games = by_title(service)
    # The add-on-only card and the Switch Online app are left out; the cartridge is kept.
    assert set(games) == {"Lantern Tide", "Orbit Gardeners", "Coral Kingdom"}
    tide = games["Lantern Tide"]
    assert tide.unplayed and tide.entries[0]["platform"] == "Switch"
    assert tide.entries[0]["store_url"].startswith("https://www.nintendo.com/en-gb/Search/")
    orbit = games["Orbit Gardeners"]
    assert orbit.playtime == 754 and orbit.entries[0]["platform"] == "Switch 2"
    assert orbit.last_played == "2026-12-01 12:30:00"  # JST to UTC
    assert games["Coral Kingdom"].playtime == 95
    state = service.state("nintendo")
    assert state["status"] == "ok"
    assert "1 Nintendo Switch Online apps were left out" in state["message"]
    assert "1 add-on-only Virtual Game Cards were left out" in state["message"]


def test_page_address_instead_of_link_is_explained(client):
    page = connect(client, "https://accounts.nintendo.com/connect/1.0.0/authorize?state=x").text
    assert "not the link behind the button" in page


def test_link_from_an_older_sign_in_is_refused(client, service):
    sign_in_link(client)
    page = connect(client, f"npf{CLIENT_ID}://auth#session_token_code={SESSION_CODE}&state=other").text
    assert "older sign-in" in page
    assert not token_file(service).exists()


def test_rejected_code(client, service):
    page = connect(client, sign_in_link(client, code="fake-used-code")).text
    assert "accept that sign-in link" in page
    assert not token_file(service).exists()


def test_refreshes_expired_access_token(client, service):
    connect(client)
    path = token_file(service)
    stored = json.loads(path.read_text())
    stored["expires_at"] = time.time() - 10
    path.write_text(json.dumps(stored))
    ok, _ = service.sync("nintendo")
    assert ok
    stored = json.loads(path.read_text())
    assert stored["access_token"] == ACCESS_2 and stored["country"] == "GB"


def test_expired_login_is_an_auth_error(client, service):
    connect(client)
    path = token_file(service)
    stored = json.loads(path.read_text())
    stored["expires_at"] = time.time() - 10
    path.write_text(json.dumps(stored))
    FAKE["refresh_rejected"] = True
    ok, msg = service.sync("nintendo")
    assert not ok and "sign in again" in msg
    assert service.state("nintendo")["status"] == "auth_error"
    assert "Lantern Tide" in by_title(service)  # games stay


def test_changed_digital_library_fails_without_removing_games(client, service):
    connect(client)
    FAKE["vgc_broken"] = True
    ok, msg = service.sync("nintendo")
    assert not ok and "Digital library" not in msg and "Virtual Game Cards" in msg
    assert "Lantern Tide" in by_title(service)


def test_play_history_alone_when_digital_library_is_off(client, service):
    connect(client)
    service.settings.set_integration("nintendo", {"vgc": True}, vgc=False)
    FAKE["vgc_broken"] = True
    ok, _ = service.sync("nintendo")
    assert ok
    assert set(by_title(service)) == {"Orbit Gardeners", "Coral Kingdom"}


def test_missing_country_is_explained(service):
    FAKE["no_country"] = True
    imp = service.importer("nintendo")
    imp.vault.put("nintendo", {"access_token": ACCESS, "expires_at": time.time() + 900, "id_token": ID_TOKEN})
    with pytest.raises(ImporterError) as exc:
        imp.fetch(ImportOptions())
    assert "country" in str(exc.value)


def test_not_connected(service):
    with pytest.raises(ImporterError) as exc:
        service.importer("nintendo").fetch(ImportOptions())
    assert exc.value.auth and "Not connected" in str(exc.value)


def test_tokens_never_shown_or_logged(client, service, caplog):
    caplog.set_level(logging.DEBUG)
    connect(client)
    pages = "".join(client.get(u).text for u in ("/settings?i=nintendo", "/sync", "/"))
    db_dump = "\n".join(service.db._conn.iterdump())
    for secret in SECRETS:
        assert secret not in pages
        assert secret not in caplog.text
        assert secret not in db_dump


def test_helpers():
    assert platform_name("OUNCE") == "Switch 2" and platform_name("BEE") == "Switch 2"
    assert platform_name("HAC") == "Switch" and platform_name(None) == "Switch"
    assert platform_name("WUP") is None and platform_name("CTR") is None
    assert country_of("gb") == "GB" and country_of("GBR") is None and country_of(None) is None
    assert jwt_claims(ID_TOKEN)["country"] == "GB" and jwt_claims("not-a-jwt") == {}
    assert is_subscription_app("Super Nintendo Entertainment System - Nintendo Switch Online")
    assert not is_subscription_app("Lantern Tide")
    assert NintendoImporter.supports_wishlist is False


def test_titles_for_other_consoles_are_left_out(service):
    cards = [
        {
            "applicationId": "0100DDDD00000000",
            "applicationName": "Fictional Quest HD",
            "apparentPlatform": "WUP",
        },
        {"applicationId": "0100EEEE00000000", "applicationName": "Pocket Saga", "apparentPlatform": "CTR"},
        {
            "applicationId": "0100FFFF00000000",
            "applicationName": "Real Switch Game",
            "apparentPlatform": "NX",
        },
    ]
    history = [{"titleId": "0100aaaa00000001", "titleName": "Old Port", "platform": "WUP"}]
    imp = service.importer("nintendo")
    items = imp.build(cards, history)
    assert [i.title for i in items] == ["Real Switch Game"]
    assert any("other consoles" in w for w in imp.warnings)
