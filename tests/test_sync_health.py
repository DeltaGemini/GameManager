"""Sync health: last success, last failure, failures in a row, login expiry and history."""

from __future__ import annotations

import json
import time

from gamemanager.sync import RUNS_KEPT

from . import conftest
from .conftest import EPIC_ACCESS, EPIC_ACCESS_2, EPIC_CODE, EPIC_REFRESH
from .test_store_logins import connect_epic, token_file


def test_success_and_failure_are_kept(client, service):
    ok, _ = service.sync("steam")
    assert ok
    st = service.state("steam")
    assert st["last_ok_at"] and st["fail_streak"] == 0 and st["last_error"] is None

    service.config.env["STEAM_API_KEY"] = "wrong-key"
    service.sync("steam")
    service.sync("steam")
    st = service.state("steam")
    assert st["fail_streak"] == 2 and st["last_error"] and st["last_error_at"]
    page = client.get("/sync").text
    assert "2 syncs in a row" in page
    assert "Recent syncs (3)" in page

    service.config.env["STEAM_API_KEY"] = conftest.FAKE_SECRET
    assert service.sync("steam")[0]
    st = service.state("steam")
    assert st["fail_streak"] == 0
    # The last problem stays on show after it works again.
    assert st["last_error"]
    page = client.get("/sync").text
    assert "Last problem" in page and "in a row" not in page

    runs = service.runs("steam")
    assert [r["ok"] for r in runs] == [1, 0, 0, 1]
    assert runs[0]["item_count"] is not None and runs[0]["seconds"] is not None


def test_history_is_trimmed(service):
    for _ in range(RUNS_KEPT + 3):
        service.sync("steam")
    n = service.db.one("SELECT COUNT(*) AS n FROM sync_runs WHERE source = 'steam'")["n"]
    assert n == RUNS_KEPT


def test_login_expiry_shown(client, service):
    connect_epic(client)
    page = client.get("/sync").text
    assert "check the login works" not in page  # connecting Epic runs its first sync
    path = token_file(service, "epic")
    stored = json.loads(path.read_text())

    stored["refresh_expires_at"] = time.time() + 3 * 86400
    path.write_text(json.dumps(stored))
    assert service.importer("epic").login_health()["state"] == "soon"
    page = client.get("/sync").text
    assert "Connect again before then" in page
    assert "the login runs out" in page  # listed under Health

    stored["refresh_expires_at"] = time.time() + 30 * 86400
    path.write_text(json.dumps(stored))
    assert service.importer("epic").login_health()["state"] == "ok"

    stored["refresh_expires_at"] = time.time() - 60
    path.write_text(json.dumps(stored))
    assert service.importer("epic").login_health()["state"] == "expired"
    assert "the login has expired" in client.get("/sync").text

    stored.pop("refresh_expires_at")
    path.write_text(json.dumps(stored))
    assert service.importer("epic").login_health()["state"] == "renews"
    assert "renews itself" in client.get("/sync").text


def test_no_refresh_token_uses_access_expiry(client, service):
    connect_epic(client)
    path = token_file(service, "epic")
    stored = json.loads(path.read_text())
    stored["refresh_token"] = None
    stored["expires_at"] = time.time() + 3600
    path.write_text(json.dumps(stored))
    health = service.importer("epic").login_health()
    assert health["state"] == "soon" and abs(health["until"] - stored["expires_at"]) < 1


def test_not_connected_has_no_login_health(service):
    assert service.importer("epic").login_health() is None


def test_health_api_has_no_secrets(client, service):
    connect_epic(client)
    service.sync("steam")
    r = client.get("/api/sync-health")
    assert r.status_code == 200
    data = r.json()
    assert data["steam"]["health"] == "ok"
    assert data["epic"]["login"]["state"] in ("renews", "ok", "soon")
    text = r.text + client.get("/sync").text
    for secret in (
        EPIC_CODE,
        EPIC_ACCESS,
        EPIC_ACCESS_2,
        EPIC_REFRESH,
        conftest.FAKE_SECRET,
        conftest.FAKE_ACCOUNT,
    ):
        assert secret not in text


def test_summary_counts(client, service):
    service.sync("steam")
    page = client.get("/sync").text
    assert 'id="health-h"' in page
    assert "Nothing needs you right now." in page or "failing or signed out" in page
