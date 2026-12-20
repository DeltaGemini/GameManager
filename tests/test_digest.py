"""ntfy digests: alerts held and sent as one daily or weekly message.
Made-up servers, topics and tokens only."""

from __future__ import annotations

from datetime import UTC, datetime

from gamemanager.importers.base import ImporterError
from gamemanager.notify import LAST_DIGEST_SETTING, MAX_QUEUED, digest_text
from tests.test_notify import _importer, _set_up, ntfy  # noqa: F401 - fixture

DIGEST = "/settings/notifications/digest"


def _digest(client, mode="daily", time="18:00", day="6", urgent="1"):
    data = {"mode": mode, "time": time, "day": day, "action": "save"}
    if urgent:
        data["urgent"] = urgent
    return client.post(DIGEST, data=data)


def test_daily_digest_holds_then_sends_one_message(client, service, ntfy, monkeypatch):  # noqa: F811
    _set_up(client)
    r = _digest(client)
    assert "One digest a day at 18:00" in r.text
    _importer(service, monkeypatch, ImporterError("Steam is down."))
    service.sync("steam")
    service.notifier.send("Ashen Choir: £4.99", "Below your price.", kind="price", priority="high")
    assert ntfy.sent == []
    assert service.notifier.queue.count() == 2
    monkeypatch.undo()
    page = client.get("/settings?i=notifications").text
    assert "2 alerts waiting" in page and "Next digest:" in page and "Send waiting alerts now" in page

    # Not due before 18:00 (UTC here), due after.
    service.settings.set(LAST_DIGEST_SETTING, datetime(2026, 12, 19, 18, 0, 5, tzinfo=UTC).isoformat())
    assert not service.digest_due(datetime(2026, 12, 20, 17, 59, tzinfo=UTC))
    assert service.digest_due(datetime(2026, 12, 20, 18, 0, tzinfo=UTC))
    assert service.send_digest(datetime(2026, 12, 20, 18, 0, tzinfo=UTC)) == 2
    assert len(ntfy.sent) == 1
    req = ntfy.sent[0]
    assert req.headers["title"] == "GameManager: 2 updates today"
    assert req.headers["priority"] == "4"  # a price drop was high priority
    body = req.content.decode()
    assert "Syncs:" in body and "Steam sync failed: Steam is down." in body
    assert "Price drops:" in body and "Ashen Choir" in body
    assert service.notifier.queue.count() == 0
    # Nothing waiting: no empty message.
    assert service.send_digest(datetime(2026, 12, 21, 18, 0, tzinfo=UTC)) == 0
    assert len(ntfy.sent) == 1


def test_login_problems_still_go_straight_away(client, service, ntfy, monkeypatch):  # noqa: F811
    _set_up(client)
    _digest(client)
    _importer(service, monkeypatch, ImporterError("The login has expired.", auth=True))
    service.sync("steam")
    assert len(ntfy.sent) == 1 and ntfy.sent[0].headers["title"] == "Steam: sign in again"
    monkeypatch.undo()
    # Unless asked to hold those too.
    _digest(client, urgent="")
    _importer(service, monkeypatch, None)
    service.sync("steam")  # "works again", low priority
    _importer(service, monkeypatch, ImporterError("The login has expired.", auth=True))
    service.sync("steam")
    assert len(ntfy.sent) == 1 and service.notifier.queue.count() == 2


def test_weekly_slot_and_day(service):
    s = service.settings
    s.set("sync_tz", "Europe/London")
    s.set("ntfy_digest", "weekly")
    s.set("ntfy_digest_time", "09:30")
    s.set("ntfy_digest_day", 0)  # Monday
    # Sunday 20 Dec 2026: the last Monday slot was 14 Dec 09:30 GMT.
    assert service.digest_slot(datetime(2026, 12, 20, 12, 0, tzinfo=UTC)) == datetime(
        2026, 12, 14, 9, 30, tzinfo=UTC
    )
    assert service.next_digest(datetime(2026, 12, 20, 12, 0, tzinfo=UTC)) == datetime(
        2026, 12, 21, 9, 30, tzinfo=UTC
    )
    # On the Monday itself, before and after the time.
    assert service.digest_slot(datetime(2026, 12, 21, 9, 29, tzinfo=UTC)).day == 14
    assert service.digest_slot(datetime(2026, 12, 21, 9, 30, tzinfo=UTC)).day == 21
    # Summer time: 09:30 in London is 08:30 UTC.
    assert service.digest_slot(datetime(2026, 7, 6, 9, 0, tzinfo=UTC)) == datetime(
        2026, 7, 6, 8, 30, tzinfo=UTC
    )


def test_first_check_starts_counting(service):
    service.settings.set("ntfy_digest", "daily")
    assert not service.digest_due(datetime(2026, 12, 20, 20, 0, tzinfo=UTC))
    assert service.settings.get(LAST_DIGEST_SETTING)


def test_failed_digest_is_kept(client, service, ntfy):  # noqa: F811
    _set_up(client)
    _digest(client)
    service.notifier.send("Steam sync failed", "Down.", kind="sync")
    ntfy.status = 500
    assert service.send_digest() == 0
    assert service.notifier.queue.count() == 1
    assert "Digest not sent" in service.state("ntfy")["message"]
    ntfy.status = 200
    r = client.post(DIGEST, data={"action": "send"})
    assert "Sent 1 held alert as one message" in r.text
    assert service.notifier.queue.count() == 0


def test_back_to_instant_flushes_held(client, service, ntfy):  # noqa: F811
    _set_up(client)
    _digest(client)
    service.notifier.send("Steam sync failed", "Down.", kind="sync")
    _digest(client, mode="instant")
    assert service.digest_due()
    service.send_digest()
    assert len(ntfy.sent) == 1 and service.notifier.queue.count() == 0
    # Now one message per event again.
    service.notifier.send("Steam sync failed", "Down.", kind="sync")
    assert len(ntfy.sent) == 2


def test_bad_values_refused(client, service):
    assert "time must be like" in _digest(client, time="25:99").text
    assert "Choose how often" in _digest(client, mode="hourly").text
    assert service.settings.get("ntfy_digest") is None


def test_switched_off_kinds_are_not_held(client, service, ntfy):  # noqa: F811
    _set_up(client)
    _digest(client)
    client.post("/settings/notifications", data={"kind_login": "1"})  # only logins
    service.notifier.send("Steam sync failed", "Down.", kind="sync")
    assert service.notifier.queue.count() == 0


def test_queue_is_capped_and_digest_is_short(service):
    service.settings.set("ntfy_digest", "daily")
    for i in range(MAX_QUEUED + 20):
        service.notifier.queue.add("sync", f"Store {i} sync failed", "x" * 300, "default")
    items = service.notifier.queue.items()
    assert len(items) == MAX_QUEUED and items[0]["title"] == "Store 20 sync failed"
    title, body, priority = digest_text(items, "this week")
    assert title == f"GameManager: {MAX_QUEUED} updates this week"
    assert len(body) <= 3600 and "more lines" in body and priority == "default"
