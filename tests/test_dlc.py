"""Owned DLC: PlayStation add-ons, honest "not known" for stores that can't
say, and DLC marked by hand. Made-up games only."""

from __future__ import annotations

import pytest

from gamemanager.importers.base import ImportedItem
from tests import conftest
from tests.test_consoles import connect_psn


def meta(service, game_id, dlc):
    service.library.set_metadata(
        game_id,
        igdb_id=None,
        year=None,
        genre=None,
        developer=None,
        description=None,
        cover_url=None,
        dlc=dlc,
    )


def dlc_of(service, title):
    g = next(g for g in service.library.all_games() if g.title == title)
    return g, {d["name"]: d for d in service.library.dlc_for(g.id)}


def test_psn_imports_bought_addons_linked_to_their_game(client, service):
    connect_psn(client)
    lantern, dlc = dlc_of(service, "Hollow Lantern")
    deep = dlc["Hollow Lantern: Deepwoods"]
    assert deep["state"] == "owned" and deep["sources"] == ["psn"]
    # Linked by name when PlayStation gives no concept id.
    _, velvet = dlc_of(service, "Velvet Orbit")
    assert velvet["Velvet Orbit Costume Pack"]["owned"]
    # PS Plus rewards, currency and inactive add-ons are left out.
    names = {g.title for g in service.library.all_games(kind="dlc")}
    assert names == {"Hollow Lantern: Deepwoods", "Velvet Orbit Costume Pack"}
    assert service.library.dlc_counts()[lantern.id] == 1
    entry = service.library.get(service.library.all_games(kind="dlc")[0].id).entries[0]
    assert entry["store_url"].startswith("https://store.playstation.com/product/EP0000-")
    page = client.get(f"/game/{lantern.id}").text
    assert "Hollow Lantern: Deepwoods" in page and "OWNED" in page


def test_psn_addons_failing_keeps_games(client, service):
    conftest.CONSOLE["psn_addons_broken"] = True
    connect_psn(client)
    assert {g.title for g in service.library.all_games()} >= {"Hollow Lantern", "Ember Rally"}
    assert not service.library.all_games(kind="dlc")
    assert "Add-ons skipped" in service.state("psn")["message"]


def test_psn_addons_off_when_dlc_switched_off(client, service):
    service.settings.set_integration("psn", enabled=True, wishlist=False, dlc=False)
    connect_psn(client)
    assert not service.library.all_games(kind="dlc")
    assert not any("entitlement" in u for u in conftest.CONSOLE["psn_requests"])


@pytest.fixture
def steam_game(service):
    service.library.apply_import("steam", [ImportedItem("1", "Starfall Drift")])
    g = next(g for g in service.library.all_games() if g.title == "Starfall Drift")
    meta(service, g.id, [("Starfall Drift: Deep Orbit", "Expansion"), ("Starfall Drift: Soundtrack", "DLC")])
    return g


def test_steam_only_dlc_is_not_known_and_can_be_marked(client, service, steam_game):
    _, dlc = dlc_of(service, "Starfall Drift")
    assert {d["state"] for d in dlc.values()} == {"unknown"}
    page = client.get(f"/game/{steam_game.id}").text
    assert "NOT KNOWN" in page and "Steam doesn’t tell other apps which DLC you own" in page
    assert "I own it</button>" in page

    r = client.post(f"/game/{steam_game.id}/dlc", data={"name": "Starfall Drift: Deep Orbit", "owned": "1"})
    assert "as owned" in r.text
    _, dlc = dlc_of(service, "Starfall Drift")
    assert (
        dlc["Starfall Drift: Deep Orbit"]["state"] == "owned" and dlc["Starfall Drift: Deep Orbit"]["by_hand"]
    )
    assert service.library.dlc_counts()[steam_game.id] == 1
    assert "marked by you" in client.get(f"/game/{steam_game.id}").text

    # The mark survives IGDB refreshing the DLC list.
    meta(service, steam_game.id, [("Starfall Drift: Deep Orbit", "Expansion")])
    _, dlc = dlc_of(service, "Starfall Drift")
    assert dlc["Starfall Drift: Deep Orbit"]["owned"]

    client.post(f"/game/{steam_game.id}/dlc", data={"name": "Starfall Drift: Deep Orbit", "owned": ""})
    _, dlc = dlc_of(service, "Starfall Drift")
    assert dlc["Starfall Drift: Deep Orbit"]["state"] == "unknown"


def test_only_known_dlc_can_be_marked(client, service, steam_game):
    r = client.post(f"/game/{steam_game.id}/dlc", data={"name": "Something Else", "owned": "1"})
    assert "a DLC listed for this game" in r.text
    assert not service.library.dlc_marks(steam_game.id)


def test_store_that_reports_dlc_says_not_owned(client, service):
    service.library.apply_import("gog", [ImportedItem("g1", "Hollow Lantern")])
    g, _ = dlc_of(service, "Hollow Lantern")
    meta(service, g.id, [("Hollow Lantern: Sunken Bells", "DLC")])
    _, dlc = dlc_of(service, "Hollow Lantern")
    assert dlc["Hollow Lantern: Sunken Bells"]["state"] == "missing"
    page = client.get(f"/game/{g.id}").text
    assert "NOT OWNED" in page and "I own it</button>" not in page


def test_marks_follow_a_merge(service, steam_game):
    lib = service.library
    lib.set_dlc_owned(steam_game.id, "Starfall Drift: Deep Orbit", True)
    other = lib.add_manual("Starfall Drift Remaster", "switch")
    assert lib.merge(other, steam_game.id)
    assert "starfall drift deep orbit" in lib.dlc_marks(other)
