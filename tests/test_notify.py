"""Scheduled sync and ntfy notifications. Made-up servers, topics and tokens only."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from gamemanager.importers.base import ImporterError
from gamemanager.notify import KINDS_SETTING, Notifier, _header

NTFY = "https://ntfy.test"
TOPIC = "made-up-topic-0001"
TOKEN = "tk_fakeNtfyTokenForTestsOnly0000"


class Ntfy:
    """A pretend ntfy server that records what it is sent."""

    def __init__(self):
        self.sent: list[httpx.Request] = []
        self.status = 200

    def factory(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.sent.append(request)
            return httpx.Response(self.status, json={"id": "x"})

        return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def ntfy(service):
    server = Ntfy()
    service.notifier._client_factory = server.factory
    return server


def _set_up(client, token=True, link=False):
    data = {"NTFY_URL": NTFY, "NTFY_TOPIC": TOPIC, "action": "save"}
    if token:
        data["NTFY_TOKEN"] = TOKEN
    if link:
        data["GM_URL"] = "http://gamemanager.test:5001"
    return client.post("/settings/notifications/server", data=data)


class FakeImporter:
    supports_wishlist = False
    warnings: list[str] = []

    def __init__(self, error: ImporterError | None):
        self.error = error

    def fetch(self, opts):
        if self.error:
            raise self.error
        return []

    def is_configured(self):
        return True


def _importer(service, monkeypatch, error):
    monkeypatch.setattr(service, "importer", lambda key: FakeImporter(error))


# ------------------------------------------------------------------ settings
def test_settings_save_and_send_test(client, service, ntfy):
    r = client.post(
        "/settings/notifications/server",
        data={"NTFY_URL": NTFY, "NTFY_TOPIC": TOPIC, "NTFY_TOKEN": TOKEN, "action": "test"},
    )
    assert "Test message sent" in r.text
    assert len(ntfy.sent) == 1
    req = ntfy.sent[0]
    assert str(req.url) == f"{NTFY}/{TOPIC}"
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert req.headers["title"] == "GameManager test"
    # Never shown, kept owner-only
    page = client.get("/settings?i=notifications").text
    for secret in (TOPIC, TOKEN, NTFY):
        assert secret not in page
    assert "SAVED HERE" in page
    path = Path(service.config.data_dir) / "settings" / "connectors.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    rows = service.db.execute("SELECT * FROM settings").fetchall()
    assert TOKEN not in repr([dict(r) for r in rows])


def test_env_file_values_work(service, ntfy):
    service.config.env.update(NTFY_URL=NTFY + "/", NTFY_TOPIC=TOPIC)
    assert service.notifier.send("Hi", "there")
    assert str(ntfy.sent[0].url) == f"{NTFY}/{TOPIC}"
    assert "authorization" not in ntfy.sent[0].headers


def test_refused_test_says_why(client, ntfy):
    ntfy.status = 403
    r = client.post(
        "/settings/notifications/server", data={"NTFY_URL": NTFY, "NTFY_TOPIC": TOPIC, "action": "test"}
    )
    assert "refused the message (HTTP 403)" in r.text
    assert TOPIC not in r.text


def test_bad_address_is_not_saved(client, service):
    r = client.post(
        "/settings/notifications/server",
        data={"NTFY_URL": "ftp://nope", "NTFY_TOPIC": TOPIC, "action": "save"},
    )
    assert "Not saved" in r.text
    assert not service.notifier.configured


def test_test_without_setup(client, ntfy):
    r = client.post("/settings/notifications/server", data={"action": "test"})
    assert "Enter the server address and topic" in r.text
    assert not ntfy.sent


def test_non_latin_titles_are_encoded():
    assert _header("Plain") == "Plain"
    assert _header("Prices › drop").startswith("=?UTF-8?B?")


# ------------------------------------------------------------------ alerts
def test_sync_failure_alerts_once_then_on_recovery(client, service, ntfy, monkeypatch):
    _set_up(client)
    _importer(service, monkeypatch, ImporterError("Steam is down."))
    service.sync("steam")
    service.sync("steam")  # still failing: no second alert
    assert len(ntfy.sent) == 1
    assert ntfy.sent[0].headers["title"] == "Steam sync failed"
    assert b"Steam is down." in ntfy.sent[0].content

    _importer(service, monkeypatch, None)
    service.sync("steam")
    assert len(ntfy.sent) == 2
    assert ntfy.sent[1].headers["title"] == "Steam works again"


def test_expired_login_alert_is_high_priority_with_a_link(client, service, ntfy, monkeypatch):
    _set_up(client, link=True)
    _importer(service, monkeypatch, ImporterError("The login has expired.", auth=True))
    service.sync("steam")
    req = ntfy.sent[0]
    assert req.headers["title"] == "Steam: sign in again"
    assert req.headers["priority"] == "4"
    assert req.headers["click"] == "http://gamemanager.test:5001/settings?i=steam"


def test_switched_off_kinds_are_not_sent(client, service, ntfy, monkeypatch):
    _set_up(client)
    client.post("/settings/notifications", data={"kind_sync": ""})  # every box unticked
    assert service.settings.get(KINDS_SETTING)["login"] is False
    _importer(service, monkeypatch, ImporterError("x", auth=True))
    service.sync("steam")
    assert not ntfy.sent


def test_nothing_sent_until_set_up(service, ntfy, monkeypatch):
    _importer(service, monkeypatch, ImporterError("x"))
    service.sync("steam")
    assert not ntfy.sent


def test_unreachable_server_never_breaks_a_sync(service, monkeypatch):
    service.config.env.update(NTFY_URL=NTFY, NTFY_TOPIC=TOPIC)

    def broken():
        def handler(request):
            raise httpx.ConnectError("no route")

        return httpx.Client(transport=httpx.MockTransport(handler))

    service.notifier._client_factory = broken
    _importer(service, monkeypatch, ImporterError("x"))
    ok, msg = service.sync("steam")
    assert not ok and msg == "x"


def test_scheduled_summary_only_when_asked(client, service, ntfy, monkeypatch):
    _set_up(client)
    _importer(service, monkeypatch, None)
    monkeypatch.setattr(service, "fetch_art", lambda: None)
    service.scheduled_sync()
    assert not ntfy.sent
    service.settings.set(KINDS_SETTING, {"synced": True})
    service.scheduled_sync()
    assert ntfy.sent and ntfy.sent[-1].headers["title"] == "Sync finished"


def test_notifier_wants():
    n = Notifier.__new__(Notifier)
    n._choices = lambda: {"price": False}
    assert n.wants("login") and not n.wants("price") and not n.wants("synced") and n.wants(None)


# ------------------------------------------------------------------ schedule
def test_nightly_schedule(service):
    s = service.settings
    s.set("sync_hours", 24)
    s.set("sync_time", "03:00")
    s.set("sync_tz", "Europe/London")
    s.set("last_auto_sync", datetime(2026, 12, 18, 3, 0, 5, tzinfo=UTC).isoformat())
    assert not service.due(datetime(2026, 12, 19, 2, 59, tzinfo=UTC))
    assert service.due(datetime(2026, 12, 19, 3, 0, tzinfo=UTC))
    s.set("last_auto_sync", datetime(2026, 12, 19, 3, 0, 30, tzinfo=UTC).isoformat())
    assert not service.due(datetime(2026, 12, 19, 22, 0, tzinfo=UTC))
    assert service.next_sync(datetime(2026, 12, 19, 22, 0, tzinfo=UTC)) == datetime(
        2026, 12, 20, 3, 0, tzinfo=UTC
    )
    # Summer time: 03:00 in London is 02:00 UTC
    s.set("last_auto_sync", datetime(2026, 7, 1, 2, 0, 30, tzinfo=UTC).isoformat())
    assert service.due(datetime(2026, 7, 2, 2, 0, tzinfo=UTC))


def test_interval_schedule_still_works(service):
    service.settings.set("sync_hours", 6)
    service.settings.set("last_auto_sync", datetime(2026, 12, 19, 0, 0, tzinfo=UTC).isoformat())
    assert not service.due(datetime(2026, 12, 19, 5, 59, tzinfo=UTC))
    assert service.due(datetime(2026, 12, 19, 6, 0, tzinfo=UTC))
    service.settings.set("sync_hours", 0)
    assert not service.due(datetime(2026, 12, 20, tzinfo=UTC))


def test_general_settings_save_time_and_zone(client, service):
    r = client.post(
        "/settings/general", data={"sync_hours": "24", "sync_time": "04:30", "sync_tz": "Europe/Berlin"}
    )
    assert "Saved." in r.text
    assert service.settings.get("sync_time") == "04:30"
    assert service.settings.get("sync_tz") == "Europe/Berlin"
    r = client.post(
        "/settings/general", data={"sync_hours": "24", "sync_time": "25:00", "sync_tz": "Mars/Base"}
    )
    assert "kept as it was" in r.text
    assert service.settings.get("sync_time") == "04:30"
    assert service.settings.get("sync_tz") == "Europe/Berlin"
    page = client.get("/settings?i=general").text
    assert "Every night" in page and "04:30" in page


def test_last_synced_is_shown_per_store(client, service):
    client.post("/sync/steam")
    page = client.get("/sync").text
    assert "Last synced:" in page and "just now" in page
    assert "Get alerts on your phone" in page
    assert "just now" in client.get("/settings?i=steam").text


def test_zone_groups_label_offsets_and_skip_aliases():
    from gamemanager.settings_store import zone_groups

    groups = dict(zone_groups(now=datetime(2026, 12, 20, 12, 0, tzinfo=UTC)))
    assert ("UTC", "UTC (UTC+00:00)") in groups["Common"]
    europe = dict(groups["Europe"])
    assert europe["Europe/London"] == "London (UTC+00:00)"
    assert europe["Europe/Paris"] == "Paris (UTC+01:00)"
    assert dict(groups["America"])["America/Argentina/Buenos_Aires"] == "Argentina / Buenos Aires (UTC-03:00)"
    keys = {k for items in groups.values() for k, _ in items}
    assert "GB" not in keys and "Etc/GMT-1" not in keys
    # a zone outside the regions that is the saved value still shows, so it stays selected
    common = dict(dict(zone_groups("Etc/GMT-1"))["Common"])
    assert "Etc/GMT-1" in common


def test_general_settings_time_zone_is_a_select(client, service):
    service.settings.set("sync_tz", "Europe/Paris")
    r = client.get("/settings", params={"i": "general"})
    assert '<select name="sync_tz" id="gm-tz"' in r.text
    assert '<option value="Europe/Paris" selected>Paris (UTC' in r.text
    assert '<option value="">Server default' in r.text
    assert "<datalist" not in r.text
    r = client.post("/settings/general", data={"sync_hours": "24", "sync_time": "03:00", "sync_tz": ""})
    assert service.settings.get("sync_tz") == ""
