"""Connector values entered on the Settings page, and the Settings layout. Made-up values only."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from fastapi.testclient import TestClient

from gamemanager.config import load_config
from gamemanager.db import Database
from gamemanager.sync import SyncService
from gamemanager.web import create_app

from .conftest import FAKE_ACCOUNT, FAKE_ADMIN, FAKE_PIN, FAKE_PROFILE, FAKE_SECRET, mock_client


def _store_file(service) -> Path:
    return Path(service.config.data_dir) / "settings" / "connectors.json"


def _save(client, key, data, follow=True):
    return client.post(f"/settings/connector/{key}", data=data, follow_redirects=follow)


def test_steam_can_be_set_up_entirely_from_settings(client, service):
    service.config.env["STEAM_API_KEY"] = ""
    service.config.env["STEAM_ACCOUNT_ID"] = ""
    assert "MISSING" in client.get("/settings?i=steam").text

    r = _save(
        client, "steam", {"STEAM_API_KEY": FAKE_SECRET, "STEAM_ACCOUNT_ID": FAKE_ACCOUNT, "action": "test"}
    )
    assert r.status_code == 200
    assert "Saved. Connection works." in r.text
    assert "SAVED HERE" in r.text
    assert FAKE_SECRET not in r.text and FAKE_ACCOUNT not in r.text

    # Kept in the data volume, readable by the app's user only.
    path = _store_file(service)
    assert path.is_file()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700

    client.post("/sync/steam")
    assert any(g.title == "Hollow Lantern" for g in service.library.all_games())


def test_values_never_reach_the_page_or_the_database(client, service):
    _save(client, "steam", {"STEAM_API_KEY": "FAKE-typed-in-settings-0001"})
    for path in ["/", "/sync", "/settings", "/settings?i=steam", "/settings?i=general"]:
        assert "FAKE-typed-in-settings-0001" not in client.get(path).text
    for table in ("settings", "integration_state"):
        rows = service.db.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608 - fixed table names
        assert "FAKE-typed-in-settings-0001" not in repr([dict(r) for r in rows])


def test_settings_value_wins_and_clearing_falls_back_to_env(client, service):
    # The env file has the right key; a wrong one typed in Settings takes over.
    r = _save(client, "steam", {"STEAM_API_KEY": "wrong", "action": "test"})
    assert "EXPIRED OR REJECTED" in r.text
    assert service.config.secret("STEAM_API_KEY") == "wrong"

    # A blank box keeps what is there.
    _save(client, "steam", {"STEAM_API_KEY": "", "action": "save"})
    assert service.config.secret("STEAM_API_KEY") == "wrong"

    # Clear: back to the env file's value, and the old "rejected" verdict goes.
    r = _save(client, "steam", {"clear_STEAM_API_KEY": "1"})
    assert service.config.secret("STEAM_API_KEY") == FAKE_SECRET
    assert service.config.source("STEAM_API_KEY") == "env"
    assert "EXPIRED OR REJECTED" not in r.text
    assert "FROM ENV FILE" in r.text
    assert not _store_file(service).exists()  # nothing left saved


def test_new_values_reset_a_rejected_status(client, service):
    service.config.env["STEAM_API_KEY"] = "wrong"
    client.post("/settings/test/steam")
    assert "EXPIRED OR REJECTED" in client.get("/settings?i=steam").text
    r = _save(client, "steam", {"STEAM_API_KEY": FAKE_SECRET})
    assert "EXPIRED OR REJECTED" not in r.text


def test_retromanager_address_and_profile_from_settings(client, service):
    service.config.env["RETROMANAGER_URL"] = ""
    service.config.env["RETROMANAGER_PROFILE"] = ""
    r = _save(
        client,
        "retro",
        {
            "RETROMANAGER_URL": "http://retromanager.test",
            "RETROMANAGER_PROFILE": FAKE_PROFILE,
            "action": "test",
        },
    )
    assert "Connection works." in r.text
    assert "retromanager.test" not in r.text


def test_bad_values_are_refused_without_echoing_them(client, service):
    r = _save(client, "retro", {"RETROMANAGER_URL": "ftp://somewhere.test"})
    assert "Not saved" in r.text and "http://" in r.text and "somewhere.test" not in r.text
    r = _save(client, "retro", {"RETROMANAGER_EXPORT_FILE": "relative/export.json"})
    assert "Not saved" in r.text and "starting with /" in r.text
    r = _save(client, "steam", {"STEAM_API_KEY": "FAKE\nline"})
    assert "Not saved" in r.text
    r = _save(client, "steam", {"STEAM_API_KEY": "x" * 3000})
    assert "too long" in r.text
    assert not _store_file(service).exists()


def test_save_and_test_with_values_missing(client, service):
    service.config.env["STEAM_ACCOUNT_ID"] = ""
    r = _save(client, "steam", {"STEAM_API_KEY": FAKE_SECRET, "action": "test"})
    assert "Fill in the missing values to test." in r.text


def test_igdb_can_be_set_up_from_settings(client, service):
    assert not service.igdb().is_configured()
    page = client.get("/settings?i=meta").text
    assert 'name="IGDB_CLIENT_ID"' in page and 'name="IGDB_CLIENT_SECRET"' in page
    _save(client, "meta", {"IGDB_CLIENT_ID": "fake-igdb-id", "IGDB_CLIENT_SECRET": "fake-igdb-secret"})
    assert service.igdb().is_configured()


def test_only_known_fields_are_saved(client, service):
    _save(client, "steam", {"STEAM_API_KEY": FAKE_SECRET, "GM_ALLOWED_NETWORKS": "0.0.0.0/0"})
    assert "GM_ALLOWED_NETWORKS" not in service.config.stored_values()
    # Logins and uploaded lists are set up their own way.
    for key in ("epic", "ubi", "psn", "nope"):
        assert _save(client, key, {"x": "y"}, follow=False).status_code == 404


def test_secret_fields_are_hidden_inputs(client):
    page = client.get("/settings?i=steam").text
    assert 'type="password"' in page and 'autocomplete="new-password"' in page
    assert "Save and test" in page


def test_without_a_data_folder_values_come_from_env_only(env):
    env = dict(env)
    env.pop("GM_DATA_DIR")
    cfg = load_config(env)
    assert not cfg.can_store
    service = SyncService(cfg, Database(":memory:"), client_factory=mock_client)
    with TestClient(create_app(cfg, service)) as c:
        page = c.get("/settings?i=steam").text
        assert "no data folder to keep settings in" in page
        assert 'name="STEAM_API_KEY"' not in page
        r = c.post("/settings/connector/steam", data={"STEAM_API_KEY": "x"})
        assert "no data folder" in r.text
    assert cfg.secret("STEAM_API_KEY") == FAKE_SECRET


# ------------------------------------------------------------------ layout


def test_phone_settings_lead_from_appearance_straight_to_themes(client):
    # No section chosen: a phone shows only the list of sections.
    page = client.get("/settings").text
    assert 'class="settings"' in page
    # Appearance chosen: only the theme picker, straight under the title, with a way back.
    page = client.get("/settings?i=appearance").text
    assert 'class="settings picked"' in page and "settings-picked" in page
    assert "data-theme-picker" in page and "All settings" in page
    main = page.split('class="settings-main"', 1)[1]
    assert main.index("data-theme-picker") < main.index("</section>")
    assert "/settings/general" not in main and "/settings/connector/" not in main


def test_each_section_shows_on_its_own(client):
    general = client.get("/settings?i=general").text
    assert 'action="/settings/general"' in general and "data-theme-picker" not in general
    steam = client.get("/settings?i=steam").text
    assert "/settings/connector/steam" in steam and "data-theme-picker" not in steam
    assert 'action="/settings/general"' not in steam
    # The General form returns to General.
    r = client.post("/settings/general", data={"sync_hours": "6"}, follow_redirects=False)
    assert "i=general" in r.headers["location"]


def test_retromanager_pin_from_settings(client, service):
    page = client.get("/settings?i=retro").text
    assert 'name="RETROMANAGER_PIN"' in page and 'inputmode="numeric"' in page
    r = _save(client, "retro", {"RETROMANAGER_PROFILE": FAKE_ADMIN, "action": "test"})
    assert "asks for a PIN" in r.text
    r = _save(client, "retro", {"RETROMANAGER_PIN": "9999", "action": "test"})
    assert "did not accept the PIN" in r.text and "9999" not in r.text
    assert "EXPIRED OR REJECTED" in r.text
    r = _save(client, "retro", {"RETROMANAGER_PIN": FAKE_PIN, "action": "test"})
    assert "Connection works." in r.text and FAKE_PIN not in r.text
    assert service.config.source("RETROMANAGER_PIN") == "settings"


def test_retromanager_pin_must_be_digits(client, service):
    r = _save(client, "retro", {"RETROMANAGER_PIN": "12ab"})
    assert "Not saved" in r.text and "4 to 8 digits" in r.text and "12ab" not in r.text
    r = _save(client, "retro", {"RETROMANAGER_PIN": "123"})
    assert "Not saved" in r.text
    assert "RETROMANAGER_PIN" not in service.config.stored_values()
