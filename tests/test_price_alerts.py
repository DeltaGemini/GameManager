"""Wishlist price alerts. Made-up games, prices, servers and topics only."""

from __future__ import annotations

import base64

import httpx
import pytest

from gamemanager.importers.base import ImportedItem
from gamemanager.web import parse_amount


def decode(header: str) -> str:
    assert header.startswith("=?UTF-8?B?") and header.endswith("?=")
    return base64.b64decode(header[10:-2]).decode()


class Ntfy:
    def __init__(self):
        self.sent: list[httpx.Request] = []

    def factory(self):
        def handler(request):
            self.sent.append(request)
            return httpx.Response(200)

        return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def ntfy(service):
    server = Ntfy()
    service.notifier._client_factory = server.factory
    service.config.env.update(NTFY_URL="https://ntfy.test", NTFY_TOPIC="made-up-topic")
    return server


@pytest.fixture
def wish(service):
    service.library.apply_import("gog", [ImportedItem("w1", "Ashen Choir", status="wishlist")])
    return next(g for g in service.library.all_games() if g.title == "Ashen Choir")


def payload(*prices, currency="GBP"):
    return {
        "query": "Ashen Choir",
        "games": [
            {
                "offers": [
                    {"price": p, "currency": currency, "store_label": "Steam", "url": "https://store.test/1"}
                    for p in prices
                ]
            }
        ],
    }


def test_drop_is_told_once_then_again_when_cheaper(service, wish, ntfy):
    service.price_alerts.set(wish.id, 10.0, "GBP")
    service._price_checked(wish, payload(12.99))
    assert not ntfy.sent
    service._price_checked(wish, payload(14.99, 8.49))
    assert len(ntfy.sent) == 1
    req = ntfy.sent[0]
    assert decode(req.headers["title"]) == "Ashen Choir: £8.49 on Steam"
    assert b"\xc2\xa310.00" in req.content  # "£10.00"
    assert req.headers["click"] == "https://store.test/1"
    service._price_checked(wish, payload(8.49))
    assert len(ntfy.sent) == 1  # same price: not again
    service._price_checked(wish, payload(6.0))
    assert len(ntfy.sent) == 2  # cheaper still
    service._price_checked(wish, payload(11.0))  # back above
    service._price_checked(wish, payload(9.0))
    assert len(ntfy.sent) == 3


def test_other_currencies_and_no_price_change_nothing(service, wish, ntfy):
    service.price_alerts.set(wish.id, 10.0, "GBP")
    service._price_checked(wish, payload(1.0, currency="USD"))
    service._price_checked(wish, {"games": []})
    assert not ntfy.sent


def test_switched_off_kind(service, wish, ntfy):
    service.settings.set("ntfy_kinds", {"price": False})
    service.price_alerts.set(wish.id, 10.0, "GBP")
    service._price_checked(wish, payload(5.0))
    assert not ntfy.sent


def test_game_page_sets_and_removes_an_alert(client, service, wish):
    page = client.get(f"/game/{wish.id}").text
    assert "Tell me when it costs less than" in page
    r = client.post(f"/game/{wish.id}/price-alert", data={"target": "£9,99"})
    assert "less than £9.99" in r.text
    assert "set up Settings › Notifications" in r.text or "Notifications" in r.text
    assert service.price_alerts.get(wish.id)["target"] == 9.99
    assert "Ashen Choir" in client.get("/settings?i=prices").text
    r = client.post(f"/game/{wish.id}/price-alert", data={"target": "lots"})
    assert "type a price" in r.text
    client.post(f"/game/{wish.id}/price-alert", data={"action": "remove"})
    assert service.price_alerts.get(wish.id) is None


def test_owned_games_have_no_alert(client, service):
    client.post("/sync/steam")
    owned = next(g for g in service.library.all_games() if g.owned)
    assert "Tell me when it costs less than" not in client.get(f"/game/{owned.id}").text
    r = client.post(f"/game/{owned.id}/price-alert", data={"target": "5"})
    assert "for wishlist games" in r.text


def test_lookups_feed_the_alert(service, wish, ntfy, monkeypatch):
    service.price_alerts.set(wish.id, 10.0, "GBP")
    monkeypatch.setattr(
        service.prices,
        "_ask",
        lambda *a, **k: {"_offers": [], "_lows": [], "query": wish.title, "fetched_ts": 0, "fetched_at": ""},
    )
    seen = []
    service.prices.on_game_price = lambda g, p: seen.append(g.id)
    service.check_price_alerts()
    assert seen == [wish.id]


def test_alert_removed_with_the_game(service, wish):
    service.price_alerts.set(wish.id, 10.0, "GBP")
    service.library.apply_import("gog", [])
    assert service.price_alerts.all() == []


@pytest.mark.parametrize(
    "text,value",
    [
        ("9.99", 9.99),
        ("9,99", 9.99),
        ("£1,299.50", 1299.5),
        ("10", 10.0),
        ("", None),
        ("0", None),
        ("abc", None),
    ],
)
def test_parse_amount(text, value):
    assert parse_amount(text) == value
