"""Collections and playing status. Made-up games only."""

from __future__ import annotations

import pytest

from gamemanager.importers.base import ImportedItem


@pytest.fixture
def games(service):
    service.library.apply_import(
        "gog",
        [
            ImportedItem("a", "Starfall Drift"),
            ImportedItem("b", "Hollow Lantern"),
            ImportedItem("c", "Velvet Circuit"),
        ],
    )
    return {g.title: g for g in service.library.all_games()}


def test_status_set_shown_and_filtered(client, service, games):
    sd = games["Starfall Drift"]
    r = client.post(f"/game/{sd.id}/status", data={"status": "playing"})
    assert "Marked as Playing." in r.text
    assert service.library.get(sd.id).play_status == "playing"
    page = client.get("/?status=playing").text
    assert "Starfall Drift" in page and "Hollow Lantern" not in page
    assert "PLAYING" in page
    none = client.get("/?status=none").text
    assert "Hollow Lantern" in none and "Starfall Drift" not in none
    client.post(f"/game/{sd.id}/status", data={"status": "nonsense"})
    assert service.library.get(sd.id).play_status is None


def test_collections_from_the_game_page(client, service, games):
    hl = games["Hollow Lantern"]
    r = client.post(f"/game/{hl.id}/collections", data={"new": "  Co-op  "})
    assert "Collections saved." in r.text
    cols = service.library.collections()
    assert [(c["name"], c["n"]) for c in cols] == [("Co-op", 1)]
    coop = cols[0]["id"]
    # Same name in other case: the same collection
    client.post(f"/game/{games['Velvet Circuit'].id}/collections", data={"new": "co-op"})
    assert service.library.collections()[0]["n"] == 2

    page = client.get(f"/?col={coop}").text
    assert "Hollow Lantern" in page and "Velvet Circuit" in page and "Starfall Drift" not in page
    # Unticking everything takes it off
    client.post(f"/game/{hl.id}/collections", data={})
    assert service.library.get(hl.id).collections == set()
    # An unknown collection id is ignored, not a crash
    client.post(f"/game/{hl.id}/collections", data={"col": ["999", "x"]})
    assert service.library.get(hl.id).collections == set()
    assert "Starfall Drift" in client.get("/?col=999").text


def test_manage_collections_in_settings(client, service, games):
    client.post("/collections", data={"name": "Play next"})
    client.post("/collections", data={"name": "Couch"})
    cid = {c["name"]: c["id"] for c in service.library.collections()}
    service.library.set_collections(games["Starfall Drift"].id, {cid["Play next"]})
    page = client.get("/settings?i=collections").text
    assert "Play next" in page and "Couch" in page
    r = client.post(f"/collections/{cid['Couch']}", data={"name": "Play next", "action": "rename"})
    assert "already a collection" in r.text
    client.post(f"/collections/{cid['Couch']}", data={"name": "Sofa co-op", "action": "rename"})
    assert {c["name"] for c in service.library.collections()} == {"Play next", "Sofa co-op"}
    client.post(f"/collections/{cid['Play next']}", data={"action": "delete"})
    assert [c["name"] for c in service.library.collections()] == ["Sofa co-op"]
    assert service.library.get(games["Starfall Drift"].id) is not None
    assert "Give the collection a name" in client.post("/collections", data={"name": "  "}).text
    assert "40 characters" in client.post("/collections", data={"name": "x" * 41}).text


def test_merging_keeps_lists_and_status(service, games):
    lib = service.library
    keep, drop = games["Starfall Drift"].id, games["Hollow Lantern"].id
    cid = lib.add_collection("Co-op")
    lib.set_collections(drop, {cid})
    lib.set_play_status(drop, "backlog")
    lib.merge(keep, drop)
    kept = lib.get(keep)
    assert kept.collections == {cid} and kept.play_status == "backlog"


def test_sidebar_and_game_page(client, service, games):
    page = client.get("/").text
    assert "Collections" in page and "Make lists like" in page
    page = client.get(f"/game/{games['Velvet Circuit'].id}").text
    assert "Your lists" in page and "Not on a list" in page
