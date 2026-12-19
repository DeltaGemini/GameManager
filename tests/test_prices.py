"""Store prices for games you don't own. Every game, price and key here is made up."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gamemanager.config import load_config
from gamemanager.db import Database
from gamemanager.importers.base import ImportedItem
from gamemanager.prices.regions import money
from gamemanager.prices.service import rank
from gamemanager.sync import SyncService
from gamemanager.web import create_app

FAKE_ITAD = "FAKE-itad-key-0000"
BROWSER = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
STEAM_ID = "920001"


class Stores:
    """A made-up set of store answers, counting every request."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.broken: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, path, params = request.url.host, request.url.path, request.url.params
        for name in self.broken:
            if name in host:
                return httpx.Response(500)
        if host == "store.steampowered.com" and path == "/api/storesearch/":
            cur = "EUR" if params.get("cc") == "DE" else "GBP"
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "type": "app",
                            "name": "Starfall Harbor",
                            "id": int(STEAM_ID),
                            "price": {"currency": cur, "initial": 1099, "final": 549},
                        },
                        {
                            "type": "app",
                            "name": "Starfall Harbor 2",
                            "id": 920002,
                            "price": {"currency": cur, "initial": 1999, "final": 1999},
                        },
                        {
                            "type": "app",
                            "name": "Starfall Harbor Soundtrack",
                            "id": 920003,
                            "price": {"currency": cur, "initial": 399, "final": 399},
                        },
                        {"type": "app", "name": "Completely Different Farm", "id": 920004},
                    ]
                },
            )
        if host == "store.steampowered.com" and path == "/api/appdetails":
            appid = params.get("appids")
            return httpx.Response(
                200,
                json={
                    appid: {
                        "success": True,
                        "data": {
                            "name": "Starfall Harbor",
                            "is_free": False,
                            "price_overview": {
                                "currency": "GBP",
                                "initial": 1099,
                                "final": 549,
                                "discount_percent": 50,
                            },
                        },
                    }
                },
            )
        if host == "catalog.gog.com":
            assert params.get("currencyCode") in ("GBP", "EUR", "USD")
            return httpx.Response(
                200,
                json={
                    "products": [
                        {
                            "id": "1990001",
                            "title": "Starfall Harbor",
                            "slug": "starfall_harbor",
                            "storeLink": "https://www.gog.com/en/game/starfall_harbor",
                            "price": {
                                "finalMoney": {"amount": "7.99", "currency": params.get("currencyCode")},
                                "baseMoney": {"amount": "7.99", "currency": params.get("currencyCode")},
                            },
                        }
                    ]
                },
            )
        if host == "searching.nintendo-europe.com":
            return httpx.Response(
                200,
                json={
                    "response": {
                        "docs": [
                            {
                                "title": "Starfall Harbor",
                                "url": "/en-gb/Games/Nintendo-Switch-download-software/Starfall-Harbor-1.html",
                                "price_regular_f": 12.49,
                                "price_lowest_f": 12.49,
                            }
                        ]
                    }
                },
            )
        if host == "displaycatalog.mp.microsoft.com" and path.endswith("/autosuggest"):
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "ProductFamilyName": "Games",
                            "Products": [
                                {"ProductId": "9FAKEXBOX001", "Title": "Starfall Harbor", "Type": "Game"}
                            ],
                        }
                    ]
                },
            )
        if host == "displaycatalog.mp.microsoft.com" and path.endswith("/products"):
            return httpx.Response(
                200,
                json={
                    "Products": [
                        {
                            "ProductId": "9FAKEXBOX002",
                            "ProductType": "Durable",
                            "LocalizedProperties": [{"ProductTitle": "Starfall Harbor Fish Pack"}],
                            "DisplaySkuAvailabilities": [
                                {
                                    "Availabilities": [
                                        {
                                            "Actions": ["Purchase"],
                                            "OrderManagementData": {
                                                "Price": {
                                                    "ListPrice": 0.0,
                                                    "MSRP": 0.0,
                                                    "CurrencyCode": "GBP",
                                                }
                                            },
                                        }
                                    ]
                                }
                            ],
                        },
                        {
                            "ProductId": "9FAKEXBOX001",
                            "ProductType": "Game",
                            "LocalizedProperties": [{"ProductTitle": "Starfall Harbor"}],
                            "DisplaySkuAvailabilities": [
                                {
                                    "Availabilities": [
                                        {
                                            "Actions": ["Details", "License"],
                                            "OrderManagementData": {
                                                "Price": {
                                                    "ListPrice": 0.0,
                                                    "MSRP": 0.0,
                                                    "CurrencyCode": "GBP",
                                                }
                                            },
                                        },
                                        {
                                            "Actions": ["Details", "Purchase"],
                                            "OrderManagementData": {
                                                "Price": {
                                                    "ListPrice": 8.99,
                                                    "MSRP": 14.99,
                                                    "CurrencyCode": "GBP",
                                                }
                                            },
                                        },
                                    ]
                                }
                            ],
                        },
                    ]
                },
            )
        if host == "www.cheapshark.com" and "title" in params:
            return httpx.Response(
                200,
                json=[
                    {"gameID": "4001", "external": "Starfall Harbor", "steamAppID": STEAM_ID},
                    {"gameID": "4002", "external": "Unrelated Puzzle Box"},
                ],
            )
        if host == "www.cheapshark.com" and "ids" in params:
            assert params["ids"] == "4001"
            return httpx.Response(
                200,
                json={
                    "4001": {
                        "info": {"title": "Starfall Harbor"},
                        "cheapestPriceEver": {"price": "3.49", "date": 1700000000},
                        "deals": [
                            {"storeID": "1", "dealID": "d-steam", "price": "6.99", "retailPrice": "13.99"},
                            {"storeID": "11", "dealID": "d-humble", "price": "5.99", "retailPrice": "13.99"},
                            {"storeID": "25", "dealID": "d-epic", "price": "7.99", "retailPrice": "13.99"},
                        ],
                    }
                },
            )
        if host == "api.isthereanydeal.com":
            if params.get("key") != FAKE_ITAD:
                return httpx.Response(403, json={"status_code": 403})
            if path == "/games/search/v1":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "itad-0001",
                            "slug": "starfall-harbor",
                            "title": "Starfall Harbor",
                            "type": "game",
                        }
                    ],
                )
            if path == "/games/prices/v3":
                assert json.loads(request.content) == ["itad-0001"]
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "itad-0001",
                            "historyLow": {"all": {"amount": 2.99, "currency": "GBP"}},
                            "deals": [
                                {
                                    "shop": {"id": 61, "name": "Steam"},
                                    "price": {"amount": 4.99, "currency": "GBP"},
                                    "regular": {"amount": 10.99, "currency": "GBP"},
                                    "cut": 55,
                                    "url": "https://store.steampowered.com/app/920001/",
                                },
                                {
                                    "shop": {"id": 16, "name": "Epic Game Store"},
                                    "price": {"amount": 6.49, "currency": "GBP"},
                                    "regular": {"amount": 10.99, "currency": "GBP"},
                                    "cut": 41,
                                    "url": "https://store.epicgames.com/p/starfall-harbor",
                                },
                            ],
                        }
                    ],
                )
        return httpx.Response(404)

    def hosts(self) -> list[str]:
        return [r.url.host for r in self.requests]


@pytest.fixture
def stores():
    return Stores()


@pytest.fixture
def svc(tmp_path, stores):
    cfg = load_config(
        {"GM_DB_PATH": ":memory:", "GM_DATA_DIR": str(tmp_path / "data"), "GM_SCHEDULER": "off"}
    )
    service = SyncService(
        cfg, Database(":memory:"), client_factory=lambda: httpx.Client(transport=httpx.MockTransport(stores))
    )
    service.prices.sleep = lambda s: None
    return service


@pytest.fixture
def web(svc):
    svc.run_in_background = lambda fn: fn()
    with TestClient(create_app(svc.config, svc)) as c:
        yield c


def wishlist(svc, title="Starfall Harbor"):
    svc.library.apply_import(
        "steam",
        [
            ImportedItem(
                external_id=STEAM_ID,
                title=title,
                status="wishlist",
                store_url=f"https://store.steampowered.com/app/{STEAM_ID}/",
            )
        ],
    )
    return next(g for g in svc.library.all_games() if g.title == title)


# ------------------------------------------------------------------ service
def test_search_finds_a_game_at_every_store_in_pounds(svc):
    pr = svc.prices.lookup("starfall harbor")
    titles = [g["title"] for g in pr["games"]]
    assert titles[0] == "Starfall Harbor"
    assert "Starfall Harbor 2" in titles  # a sequel is offered too, lower down
    assert "Starfall Harbor Fish Pack" not in titles  # Xbox add-ons are left out
    assert not any("Soundtrack" in t for t in titles)
    assert "Completely Different Farm" not in titles
    game = pr["games"][0]
    shown = [(o["store_label"], o["price_text"]) for o in game["offers"]]
    assert shown == [
        ("Steam", "£5.49"),
        ("GOG", "£7.99"),
        ("Xbox Store", "£8.99"),
        ("Nintendo eShop", "£12.49"),
    ]
    assert game["best"]["store_label"] == "Steam"
    assert game["offers"][0]["cut"] == 50 and game["offers"][0]["regular_text"] == "£10.99"
    assert game["offers"][0]["url"] == f"https://store.steampowered.com/app/{STEAM_ID}/"
    # CheapShark's other stores are kept apart (US dollars); its Steam deal is dropped
    # because Steam itself was asked in pounds.
    assert [(o["store_label"], o["price_text"]) for o in game["other"]] == [
        ("Humble Store", "US$5.99"),
        ("Epic Games Store", "US$7.99"),
    ]
    assert game["other"][0]["url"].startswith("https://www.cheapshark.com/redirect?dealID=")
    assert game["low"] == {"text": "US$3.49", "via": "CheapShark", "when": "2023-11-14", "currency": "USD"}
    assert set(game["platforms"]) == {"PC", "Switch", "Xbox"}
    assert pr["errors"] == []
    assert [link["label"] for link in pr["links"]] == ["PlayStation Store", "Epic Games Store"]
    assert all(
        "Starfall%20Harbor" in link["url"] or "starfall%20harbor" in link["url"] for link in pr["links"]
    )


def test_prices_are_kept_until_they_are_too_old(svc, stores):
    clock = [1_000_000.0]
    svc.prices.clock = lambda: clock[0]
    svc.prices.lookup("Starfall Harbor")
    asked = len(stores.requests)
    assert asked > 0
    again = svc.prices.lookup("starfall  harbor")  # same words, different spacing and case
    assert len(stores.requests) == asked and again["stale"] is False
    clock[0] += 11 * 3600
    svc.prices.lookup("Starfall Harbor")
    assert len(stores.requests) == asked  # 12 hours by default
    assert svc.prices.cached("q:starfall harbor")["stale"] is False
    clock[0] += 2 * 3600
    assert svc.prices.cached("q:starfall harbor")["stale"] is True
    svc.prices.lookup("Starfall Harbor")
    assert len(stores.requests) > asked
    asked = len(stores.requests)
    svc.prices.lookup("Starfall Harbor", force=True)
    assert len(stores.requests) > asked


def test_one_store_failing_does_not_hide_the_others(svc, stores):
    stores.broken.add("gog")
    pr = svc.prices.lookup("Starfall Harbor")
    assert pr["errors"] == [{"store": "GOG", "message": "GOG answered HTTP 500."}]
    assert "Steam" in [o["store_label"] for o in pr["games"][0]["offers"]]


def test_stores_switched_off_are_not_asked(svc, stores):
    svc.prices.save_options("GB", 12, {"steam": True, "epic": True})
    pr = svc.prices.lookup("Starfall Harbor")
    assert set(stores.hosts()) == {"store.steampowered.com"}
    assert [link["label"] for link in pr["links"]] == ["Epic Games Store"]  # no PlayStation link


def test_itad_key_gives_local_prices_and_replaces_cheapshark(svc, stores):
    svc.config.save_values({"ITAD_API_KEY": FAKE_ITAD})
    game = svc.prices.lookup("Starfall Harbor")["games"][0]
    assert "www.cheapshark.com" not in stores.hosts()
    labels = [(o["store_label"], o["price_text"], o["via"]) for o in game["offers"]]
    # Steam was asked directly, so IsThereAnyDeal's Steam price is not shown twice.
    assert ("Steam", "£5.49", "") in labels
    assert ("Epic Game Store", "£6.49", "IsThereAnyDeal") in labels
    assert not any(label == "Steam" and via for label, _, via in labels)
    assert game["other"] == []
    assert game["low"]["text"] == "£2.99" and game["low"]["via"] == "IsThereAnyDeal"
    assert all(FAKE_ITAD not in json.dumps(p) for p in [game])


def test_a_bad_itad_key_is_reported_on_its_own(svc):
    svc.config.save_values({"ITAD_API_KEY": "FAKE-wrong-key"})
    pr = svc.prices.lookup("Starfall Harbor")
    assert pr["errors"][0]["store"] == "IsThereAnyDeal"
    assert "refused" in pr["errors"][0]["message"]
    assert pr["games"][0]["offers"]


def test_other_countries(svc, stores):
    svc.prices.save_options(
        "DE", 12, {k: True for k in ("steam", "gog", "nintendo", "xbox", "cheapshark", "itad")}
    )
    game = svc.prices.lookup("Starfall Harbor")["games"][0]
    assert game["offers"][0]["price_text"] == "€5.49"
    nintendo = [r for r in stores.requests if r.url.host == "searching.nintendo-europe.com"]
    assert nintendo and nintendo[0].url.path == "/de/select"
    stores.requests.clear()
    svc.prices.save_options("US", 12, {k: True for k in ("steam", "gog", "nintendo", "xbox", "cheapshark")})
    svc.prices.lookup("Starfall Harbor", force=True)
    assert "searching.nintendo-europe.com" not in stores.hosts()  # Nintendo's European store only


def test_a_wishlist_game_uses_its_own_steam_app(svc, stores):
    g = wishlist(svc)
    pr = svc.prices.lookup_game(g)
    steam = [r for r in stores.requests if r.url.host == "store.steampowered.com"]
    assert [r.url.path for r in steam] == ["/api/appdetails"]
    assert steam[0].url.params["appids"] == STEAM_ID
    assert len(pr["games"]) == 1  # the sequel is never taken for it
    assert pr["best"]["price_text"] == "£5.49"
    assert svc.prices.best_prices([g.id]) == {g.id: "£5.49 on Steam"}


def test_wishlist_run_skips_games_with_fresh_prices(svc, stores):
    g = wishlist(svc)
    svc.refresh_wishlist_prices()
    assert svc.prices.best_prices([g.id])
    assert svc.state("prices")["status"] == "ok"
    asked = len(stores.requests)
    svc.refresh_wishlist_prices()
    assert len(stores.requests) == asked
    svc.refresh_wishlist_prices(force=True)
    assert len(stores.requests) > asked


def test_rank_and_money():
    assert rank("hades", "Hades") == 1.0
    assert rank("hades", "Hades II") > 0.5
    assert rank("hades 2", "Hades") < 0.5
    assert rank("witcher 3", "The Witcher 3: Wild Hunt") >= 0.7
    assert money(5.24, "GBP") == "£5.24"
    assert money(0, "GBP") == "Free"
    assert money(9.99, "USD", "GBP") == "US$9.99"
    assert money(9.99, "USD", "USD") == "$9.99"
    assert money(1234.5, "EUR") == "€1,234.50"


# -------------------------------------------------------------------- pages
def test_pages_never_ask_the_stores_while_loading(web, svc, stores):
    g = wishlist(svc)
    for path in (
        "/",
        "/?own=wish",
        f"/game/{g.id}",
        "/check?q=Starfall+Harbor",
        "/check",
        "/settings?i=prices",
    ):
        assert web.get(path).status_code == 200
    assert stores.requests == []


def test_check_finds_a_game_not_in_the_library(web, stores):
    page = web.get("/check?q=Starfall+Harbor").text
    assert "Not in your collection" in page
    assert 'data-auto="1"' in page  # nothing matched, so the page asks the stores by itself
    assert 'data-prices-load="/prices?q=Starfall%20Harbor"' in page
    frag = web.get("/prices?q=Starfall+Harbor").text
    assert "NOT IN YOUR LIBRARY" in frag
    assert "£5.49" in frag and "Nintendo eShop" in frag and "Xbox Store" in frag
    assert f'href="https://store.steampowered.com/app/{STEAM_ID}/"' in frag
    assert 'rel="noopener noreferrer"' in frag
    assert "Lowest price ever seen" in frag
    assert "<html" not in frag
    # Each shop's icon, from the local sprite (the fragment is drawn on its own)
    for icon in ("#si-steam", "#si-switch", "#si-xbox"):
        assert icon in frag, icon
    assert "/static/icons/stores.svg" in frag
    # The same search, kept: shown in the page with no new requests.
    asked = len(stores.requests)
    page = web.get("/check?q=Starfall+Harbor").text
    assert "£5.49" in page and 'data-auto="1"' not in page
    assert len(stores.requests) == asked


def test_check_without_javascript(web):
    page = web.get("/check?q=Starfall+Harbor&prices=1").text
    assert "Cheapest now" in page and "£5.49" in page
    assert "Check again" in page


def test_check_shows_wishlist_and_owned_matches(web, svc):
    g = wishlist(svc)
    frag = web.get("/prices?q=Starfall+Harbor").text
    assert f'href="/game/{g.id}"' in frag and "ON YOUR STEAM WISHLIST" in frag
    svc.library.add_manual("Starfall Harbor 2", "switch")
    frag = web.get("/prices?q=Starfall+Harbor&refresh=1").text
    assert "YOU OWN IT" in frag
    # The library is found first, so the page offers prices but doesn't ask by itself.
    page = web.get("/check?q=Starfall+Harbor+2").text
    assert 'data-auto="1"' not in page and "Check prices for" in page


def test_wishlist_game_prices(web, svc, stores):
    g = wishlist(svc)
    page = web.get(f"/game/{g.id}").text
    assert "Not checked yet" in page and f'data-prices-load="/prices?game={g.id}"' in page
    frag = web.get(f"/prices?game={g.id}").text
    assert "£5.49" in frag and "GOG" in frag
    page = web.get(f"/game/{g.id}").text
    assert "From £5.49" in page
    listing = web.get("/?own=wish").text
    assert '<span class="badge price">£5.49 on Steam</span>' in listing
    assert "Check wishlist prices" in listing
    covers = web.get("/?own=wish&view=covers").text
    assert '<span class="game-flag wish">£5.49</span>' in covers
    # Owned games have no price section.
    svc.library.add_manual("Owned Lighthouse", "gog")
    owned = next(x for x in svc.library.all_games() if x.title == "Owned Lighthouse")
    assert "Not checked yet" not in web.get(f"/game/{owned.id}").text
    assert web.get("/prices?game=99999").status_code == 404


def test_check_all_wishlist_prices(web, svc):
    g = wishlist(svc)
    resp = web.post("/prices/wishlist", data={"back": "/?own=wish"}, headers=BROWSER, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"].startswith("/?own=wish&msg=")
    assert svc.prices.best_prices([g.id])
    resp = web.post(
        "/prices/wishlist", data={"back": "//elsewhere.example"}, headers=BROWSER, follow_redirects=False
    )
    assert resp.headers["location"].startswith("/?own=wish")


def test_price_api(web, svc):
    assert web.get("/api/prices?q=Starfall+Harbor").json()["games"][0]["title"] == "Starfall Harbor"
    g = wishlist(svc)
    assert web.get(f"/api/prices?game={g.id}").json()["best"]["price"] == 5.49
    assert web.get("/api/prices?q=").status_code == 400


def test_price_settings(web, svc):
    page = web.get("/settings?i=prices").text
    assert "United Kingdom (£)" in page and "IsThereAnyDeal" in page and "NOT SET" in page
    resp = web.post(
        "/settings/prices",
        data={"region": "FR", "hours": "24", "store_steam": "1", "store_gog": "1"},
        headers=BROWSER,
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert svc.prices.region.code == "FR" and svc.prices.ttl == 24 * 3600
    assert svc.prices.stores() == {
        "steam": True,
        "gog": True,
        "nintendo": False,
        "xbox": False,
        "cheapshark": False,
        "psn": False,
        "epic": False,
        "itad": False,
    }
    # A made-up country falls back to what was set.
    web.post("/settings/prices", data={"region": "XX", "hours": "5"}, headers=BROWSER)
    assert svc.prices.region.code == "FR" and svc.prices.ttl == 12 * 3600


def test_itad_key_in_settings_is_never_shown(web, svc):
    resp = web.post(
        "/settings/prices/key", data={"ITAD_API_KEY": FAKE_ITAD, "action": "test"}, headers=BROWSER
    )
    assert "IsThereAnyDeal accepted the key." in resp.text
    assert FAKE_ITAD not in resp.text
    assert svc.config.secret("ITAD_API_KEY") == FAKE_ITAD
    assert "SET · WORKS" in web.get("/settings?i=prices").text
    resp = web.post(
        "/settings/prices/key", data={"ITAD_API_KEY": "FAKE-wrong", "action": "test"}, headers=BROWSER
    )
    assert "refused" in resp.text and "REJECTED" in web.get("/settings?i=prices").text
    web.post("/settings/prices/key", data={"clear": "1"}, headers=BROWSER)
    assert not svc.config.has("ITAD_API_KEY")


def test_forget_kept_prices(web, svc):
    svc.prices.lookup("Starfall Harbor")
    assert "1 price look-ups" in web.get("/settings?i=prices").text
    resp = web.post("/settings/prices/clear", headers=BROWSER)
    assert "Forgot 1 kept price look-ups" in resp.text
    assert svc.prices.cached("q:starfall harbor") is None


def test_xbox_search_tries_again_with_the(svc, stores):
    seen = []

    def handler(request):
        if request.url.host == "displaycatalog.mp.microsoft.com" and request.url.path.endswith(
            "/autosuggest"
        ):
            seen.append(request.url.params["query"])
            if not request.url.params["query"].startswith("the "):
                return httpx.Response(200, json={"Results": [], "TotalResultCount": 0})
        return stores(request)

    svc.prices._client_factory = lambda: httpx.Client(transport=httpx.MockTransport(handler))
    game = svc.prices.lookup("Starfall Harbor")["games"][0]
    assert seen == ["Starfall Harbor", "the Starfall Harbor"]
    assert "Xbox Store" in [o["store_label"] for o in game["offers"]]
