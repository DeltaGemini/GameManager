import json

import pytest

from gamemanager.importers.base import ImporterError, ImportOptions
from gamemanager.importers.retromanager import parse_games
from gamemanager.metadata.igdb import best_match

from .conftest import FIXTURES


def test_steam_owned_and_wishlist(service):
    items = service.importer("steam").fetch(ImportOptions(wishlist=True))
    by_id = {i.external_id: i for i in items}
    assert by_id["910001"].title == "Starfall Drift"
    assert by_id["910001"].status == "owned"
    assert by_id["910001"].store_url == "https://store.steampowered.com/app/910001/"
    # Wishlisted game gets its name from the store lookup.
    assert by_id["910010"].title == "Ashen Choir"
    assert by_id["910010"].status == "wishlist"
    # Wishlisted DLC is linked to its base game.
    assert by_id["910011"].kind == "dlc"
    assert by_id["910011"].parent_external_id == "910002"
    # An owned game that is also on the wishlist stays owned only.
    assert [i.status for i in items if i.external_id == "910002"] == ["owned"]


def test_steam_without_wishlist(service):
    items = service.importer("steam").fetch(ImportOptions(wishlist=False))
    assert {i.status for i in items} == {"owned"}


def test_steam_bad_key_is_auth_error(service):
    service.config.env["STEAM_API_KEY"] = "wrong"
    with pytest.raises(ImporterError) as exc:
        service.importer("steam").fetch(ImportOptions())
    assert exc.value.auth
    assert "wrong" not in str(exc.value)


def test_steam_missing_credentials(service):
    service.config.env["STEAM_ACCOUNT_ID"] = ""
    imp = service.importer("steam")
    assert not imp.is_configured()
    assert imp.missing() == ["STEAM_ACCOUNT_ID"]


def test_retromanager_http(service):
    items = service.importer("retro").fetch(ImportOptions())
    titles = {i.title: i for i in items}
    assert set(titles) == {"Paper Comet", "Dungeon Ledger", "Crystal Fathom"}
    assert titles["Dungeon Ledger"].year == 1991
    assert titles["Dungeon Ledger"].platform == "Handheld"
    assert titles["Paper Comet"].store_url == "http://retromanager.test/games/paper-comet"
    assert titles["Crystal Fathom"].store_url == "http://retromanager.test/games/crystal-fathom"


def test_retromanager_export_file(service):
    service.config.env["RETROMANAGER_URL"] = ""
    service.config.env["RETROMANAGER_EXPORT_FILE"] = str(FIXTURES / "retromanager_games.json")
    items = service.importer("retro").fetch(ImportOptions())
    assert len(items) == 3
    assert all(i.store_url is None for i in items if i.title != "Crystal Fathom")


def test_retromanager_accepts_plain_list():
    data = json.loads((FIXTURES / "retromanager_games.json").read_text())["games"]
    assert len(parse_games(data, "", "")) == 3
    with pytest.raises(ImporterError):
        parse_games({"unexpected": True}, "", "")


def test_igdb_best_match():
    results = [
        {"id": 1, "name": "Hollow Lantern 2"},
        {
            "id": 2,
            "name": "Hollow Lantern",
            "first_release_date": 1609459200,
            "summary": "Made up.",
            "cover": {"image_id": "abc123"},
            "genres": [{"name": "Platform"}],
            "involved_companies": [{"developer": True, "company": {"name": "Ninefold Studio"}}],
            "dlcs": [{"name": "Lantern Skins Pack"}],
            "expansions": [{"name": "The Deep Choir"}],
        },
    ]
    meta = best_match("Hollow Lantern", results)
    assert meta.igdb_id == 2
    assert meta.year == 2021
    assert meta.developer == "Ninefold Studio"
    assert meta.cover_url.endswith("/abc123.jpg")
    assert ("The Deep Choir", "Expansion") in meta.dlc
    assert best_match("Completely Different", results) is None
