"""Ubisoft Connect, EA app and Switch: lists uploaded in Settings. Made-up games only."""

import json

import pytest

from gamemanager.importers.files import ListError, parse_list


def upload(client, key, name, content, ctype="text/csv"):
    return client.post(
        f"/settings/upload/{key}", files={"file": (name, content.encode(), ctype)}, follow_redirects=True
    )


def by_title(service):
    return {g.title: g for g in service.library.all_games()}


def test_parse_csv_with_header():
    rows = parse_list(
        b"Name,Status,Type,Base Game,URL\n"
        b"Starfall Drift,owned,game,,https://store.example/starfall\n"
        b"Starfall Drift: Deep Orbit,owned,dlc,Starfall Drift,http://insecure.example/x\n"
        b"Ashen Choir,wishlist,,,\n"
        b",owned,,,\n"
    )
    assert [(r["title"], r["status"], r["type"]) for r in rows] == [
        ("Starfall Drift", "owned", "game"),
        ("Starfall Drift: Deep Orbit", "owned", "dlc"),
        ("Ashen Choir", "wishlist", "game"),
    ]
    assert rows[0]["store_url"] == "https://store.example/starfall"
    assert rows[1]["store_url"] == ""  # only https links are kept
    assert rows[1]["base_game"] == "Starfall Drift"


def test_parse_plain_list_and_semicolons():
    assert [r["title"] for r in parse_list(b"Paper Comet\nDungeon Ledger\n")] == [
        "Paper Comet",
        "Dungeon Ledger",
    ]
    rows = parse_list(b"title;status\nCrystal Fathom;wishlist\n")
    assert rows == [
        {
            "title": "Crystal Fathom",
            "status": "wishlist",
            "type": "game",
            "base_game": "",
            "store_url": "",
            "platform": "",
        }
    ]


def test_parse_json():
    rows = parse_list(
        json.dumps({"games": [{"title": "Glass Orchard", "type": "expansion"}, "Copper Saints"]}).encode()
    )
    assert [(r["title"], r["type"]) for r in rows] == [("Glass Orchard", "dlc"), ("Copper Saints", "game")]


@pytest.mark.parametrize(
    "data, words",
    [
        (b"", "empty"),
        (b"title,status\nX,borrowed\n", "status must be"),
        (b"[1, 2]", "No games"),
        (b"{not json", "could not be read"),
        (b"title\n" + b"x\n" * 20001, "more than"),
    ],
)
def test_parse_errors(data, words):
    with pytest.raises(ListError) as exc:
        parse_list(data)
    assert words in str(exc.value)


def test_upload_ubisoft_list(client, service):
    page = client.get("/settings?i=ubi").text
    assert "Upload list" in page and "NOT SET" in page
    r = upload(
        client,
        "ubi",
        "ubisoft.csv",
        "title,status,type,base_game\n"
        "Hollow Lantern,owned,game,\n"
        "Hollow Lantern: Ember Pack,owned,dlc,Hollow Lantern\n"
        "Vessel of Nine,wishlist,game,\n",
    )
    assert "Uploaded 3 games" in r.text
    games = by_title(service)
    assert set(games) == {"Hollow Lantern", "Vessel of Nine"}
    lantern = games["Hollow Lantern"]
    assert lantern.entries[0]["store_url"] == "https://store.ubisoft.com/search?q=Hollow+Lantern"
    assert [d["name"] for d in service.library.dlc_for(lantern.id)] == ["Hollow Lantern: Ember Pack"]
    assert "3 GAMES" in client.get("/settings?i=ubi").text

    # A new upload replaces the old list.
    upload(client, "ubi", "ubisoft.csv", "title\nHollow Lantern\n")
    assert set(by_title(service)) == {"Hollow Lantern"}


def test_upload_merges_with_steam_and_dlc_finds_other_store_game(client, service):
    client.post("/sync/steam")
    upload(
        client,
        "ea",
        "ea.json",
        json.dumps(
            [
                {"title": "Hollow Lantern"},
                {"title": "Hollow Lantern: Bonus Maps", "type": "dlc", "base_game": "Hollow Lantern"},
            ]
        ),
        "application/json",
    )
    lantern = by_title(service)["Hollow Lantern"]
    assert set(lantern.owned_sources) == {"steam", "ea"}
    assert "Hollow Lantern: Bonus Maps" in [d["name"] for d in service.library.dlc_for(lantern.id)]


def test_bad_upload_is_explained(client, service):
    r = upload(client, "ea", "ea.csv", "title,status\nX,borrowed\n")
    assert "List not imported" in r.text and "status must be" in r.text
    assert not by_title(service)


def test_switch_list_and_manual_entries(client, service):
    page = client.get("/settings?i=switch").text
    assert "Add a game by hand" in page and "Upload list" in page
    assert "MANUAL" in client.get("/sync").text
    client.post(
        "/manual",
        data={"title": "Moss Lantern", "source": "switch", "status": "owned", "platform": "Cartridge"},
    )
    upload(client, "switch", "switch.csv", "title,platform\nPaper Comet Deluxe,Digital\n")
    assert set(by_title(service)) == {"Moss Lantern", "Paper Comet Deluxe"}
    # Removing the list removes its games, but keeps those added by hand.
    r = client.post("/settings/list/switch/remove", follow_redirects=True)
    assert "List removed" in r.text
    assert set(by_title(service)) == {"Moss Lantern"}


def test_list_template(client):
    r = client.get("/settings/list-template.csv")
    assert r.status_code == 200 and r.text.startswith("title,status,type,base_game")


def test_upload_to_wrong_source(client):
    assert (
        client.post(
            "/settings/upload/steam", files={"file": ("a.csv", b"title\nX\n", "text/csv")}
        ).status_code
        == 404
    )
    assert client.post("/settings/connect/ubi", data={"code": "x"}).status_code == 404


def test_list_respects_wishlist_switch(client, service):
    service.settings.set_integration("ubi", wishlist=False)
    upload(client, "ubi", "u.csv", "title,status\nHollow Lantern,owned\nVessel of Nine,wishlist\n")
    assert set(by_title(service)) == {"Hollow Lantern"}
