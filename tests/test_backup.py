"""Backup and restore. Made-up values only."""

from __future__ import annotations

import io
import json
import os
import stat
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gamemanager.backup import BackupError, BackupService, decrypt, encrypt
from gamemanager.config import load_config
from gamemanager.db import Database
from gamemanager.sync import SyncService
from gamemanager.vault import import_vault, token_vault
from gamemanager.web import create_app

from .conftest import FAKE_SECRET, mock_client, public_resolver

PASS = "correct horse battery"
TOKEN = "fake-backup-refresh-token-0001"
TYPED = "FAKE-typed-key-for-backup-0001"


def _seed(client, service):
    client.post("/sync/steam")
    service.settings.set("price_region", "DE")
    service.config.save_values({"ITAD_API_KEY": TYPED})
    token_vault(service.config.data_dir).put("epic", {"refresh_token": TOKEN})
    import_vault(service.config.data_dir).put("ubi", {"rows": [{"title": "Made Up Game"}]})


def _download(client, **data) -> bytes:
    form = {"passphrase": "", "passphrase2": "", **data}
    r = client.post("/settings/backup/create", data=form, follow_redirects=False)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert "gamemanager-backup-" in r.headers["content-disposition"]
    return r.content


def _fresh(tmp_path, name="other"):
    env = {
        "GM_DB_PATH": ":memory:",
        "GM_DATA_DIR": str(tmp_path / name),
        "GM_SCHEDULER": "off",
        "STEAM_API_KEY": FAKE_SECRET,
    }
    svc = SyncService(load_config(env), Database(":memory:"), client_factory=mock_client)
    svc.art.resolver = public_resolver
    svc.art.sleep = lambda seconds: None
    svc.run_in_background = lambda fn: fn()
    return svc


def _restore(client, blob: bytes, passphrase: str = "", confirm: bool = True):
    data = {"passphrase": passphrase}
    if confirm:
        data["confirm"] = "1"
    return client.post(
        "/settings/backup/restore",
        data=data,
        files={"file": ("backup.zip", blob, "application/zip")},
    )


def test_backup_without_passphrase_has_no_secrets(client, service):
    _seed(client, service)
    blob = _download(client)
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = set(zf.namelist())
    assert {"manifest.json", "gamemanager.db", "imports/ubi.json"} <= names
    assert "secrets.enc" not in names
    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["app"] == "GameManager" and "keys and logins" not in manifest["contains"]
    everything = b"".join(zf.read(n) for n in names)
    for secret in (TOKEN, TYPED, FAKE_SECRET):
        assert secret.encode() not in everything
    # Nothing is left behind on the server.
    tmp = Path(service.config.data_dir) / "backups" / ".tmp"
    assert not tmp.exists() or not any(tmp.iterdir())


def test_secrets_are_encrypted_with_a_passphrase(client, service):
    _seed(client, service)
    blob = _download(client, passphrase=PASS, passphrase2=PASS)
    zf = zipfile.ZipFile(io.BytesIO(blob))
    sealed = zf.read("secrets.enc")
    for secret in (TOKEN, TYPED):
        assert secret.encode() not in blob
    assert TOKEN in decrypt(sealed, PASS).decode()
    with pytest.raises(BackupError, match="Wrong passphrase"):
        decrypt(sealed, "a different passphrase")


def test_passphrase_rules(client, service):
    r = client.post("/settings/backup/create", data={"passphrase": "short", "passphrase2": "short"})
    assert "at least 10 characters" in r.text
    r = client.post("/settings/backup/create", data={"passphrase": PASS, "passphrase2": PASS + "x"})
    assert "two passphrases are different" in r.text


def test_full_restore_on_another_server(client, service, tmp_path):
    _seed(client, service)
    games = len(service.library.all_games())
    assert games
    blob = _download(client, passphrase=PASS, passphrase2=PASS)

    other = _fresh(tmp_path)
    with TestClient(create_app(other.config, other)) as c2:
        r = _restore(c2, blob, PASS)
        assert "Restored the backup" in r.text and "keys and logins" in r.text
        assert len(other.library.all_games()) == games
        assert other.settings.get("price_region") == "DE"
        assert other.config.secret("ITAD_API_KEY") == TYPED
        assert token_vault(other.config.data_dir).get("epic") == {"refresh_token": TOKEN}
        assert import_vault(other.config.data_dir).get("ubi")
        path = Path(other.config.data_dir) / "settings" / "connectors.json"
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        # Restored values are never shown.
        assert TYPED not in c2.get("/settings?i=prices").text
        assert "Hollow Lantern" in c2.get("/?q=Hollow").text


def test_wrong_passphrase_changes_nothing(client, service, tmp_path):
    _seed(client, service)
    blob = _download(client, passphrase=PASS, passphrase2=PASS)
    other = _fresh(tmp_path)
    with TestClient(create_app(other.config, other)) as c2:
        r = _restore(c2, blob, "not the passphrase")
        assert "Wrong passphrase" in r.text and "Nothing was changed" in r.text
        assert other.library.all_games() == []
        assert not BackupService(other.config, other.db).safety_copies()


def test_restore_without_passphrase_keeps_this_servers_logins(client, service, tmp_path):
    _seed(client, service)
    blob = _download(client, passphrase=PASS, passphrase2=PASS)
    other = _fresh(tmp_path)
    token_vault(other.config.data_dir).put("gog", {"refresh_token": "fake-other-server-token"})
    with TestClient(create_app(other.config, other)) as c2:
        r = _restore(c2, blob)
        assert "no passphrase was given" in r.text
        assert other.library.all_games()
        assert token_vault(other.config.data_dir).get("gog")
        assert token_vault(other.config.data_dir).get("epic") is None


def test_restore_needs_the_box_ticked_and_keeps_a_safety_copy(client, service):
    _seed(client, service)
    blob = _download(client)
    r = _restore(client, blob, confirm=False)
    assert "Tick the box" in r.text
    assert not BackupService(service.config, service.db).safety_copies()
    r = _restore(client, blob)
    assert "Restored the backup" in r.text
    copies = BackupService(service.config, service.db).safety_copies()
    assert len(copies) == 1
    assert stat.S_IMODE(os.stat(copies[0]).st_mode) == 0o600
    assert copies[0].name in client.get("/settings?i=backup").text


def test_restore_refused_while_a_sync_runs(client, service):
    blob = _download(client)
    service._running.add("steam")
    try:
        assert "a sync or picture run is going on" in _restore(client, blob).text
    finally:
        service._running.discard("steam")


@pytest.mark.parametrize(
    "members",
    [
        {"manifest.json": b"{}", "notes.txt": b"x"},
        {"manifest.json": json.dumps({"app": "GameManager", "format": 1}).encode(), "../escape.db": b"x"},
        {"manifest.json": json.dumps({"app": "GameManager", "format": 99}).encode(), "gamemanager.db": b"x"},
        {
            "manifest.json": json.dumps({"app": "GameManager", "format": 1}).encode(),
            "gamemanager.db": b"junk",
        },
    ],
)
def test_bad_files_are_refused(client, service, members):
    _seed(client, service)
    before = len(service.library.all_games())
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    r = _restore(client, out.getvalue())
    assert "Restored" not in r.text
    assert len(service.library.all_games()) == before
    assert "Restored" not in _restore(client, b"not a zip at all").text


def test_pictures_go_along_only_when_asked(client, service, tmp_path):
    client.post("/sync/steam")
    service.fetch_art()
    kept = service.db.one("SELECT COUNT(*) AS n FROM art")["n"]
    assert kept

    with_pics = _download(client, pictures="1")
    assert any(n.startswith("media/") for n in zipfile.ZipFile(io.BytesIO(with_pics)).namelist())
    other = _fresh(tmp_path, "with")
    with TestClient(create_app(other.config, other)) as c2:
        _restore(c2, with_pics)
    assert other.db.one("SELECT COUNT(*) AS n FROM art")["n"] == kept
    row = other.db.one("SELECT file FROM art LIMIT 1")
    assert (Path(other.config.data_dir) / "media" / row["file"]).is_file()

    without = _download(client)
    assert not any(n.startswith("media/") for n in zipfile.ZipFile(io.BytesIO(without)).namelist())
    other = _fresh(tmp_path, "without")
    with TestClient(create_app(other.config, other)) as c2:
        r = _restore(c2, without)
        assert "fetched again" in r.text
    assert other.db.one("SELECT COUNT(*) AS n FROM art")["n"] == 0
    assert other.art.pending() > 0


def test_settings_page_says_what_is_included(client, service):
    _seed(client, service)
    page = client.get("/settings?i=backup").text
    assert "Backup and restore" in page
    assert "env file" in page and "encrypted" in page
    assert TYPED not in page and TOKEN not in page


def test_encrypt_round_trip():
    assert decrypt(encrypt(b"made up", PASS), PASS) == b"made up"
