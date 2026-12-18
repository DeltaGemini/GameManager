import pytest

from gamemanager.importers.base import ImporterError, ImportOptions
from gamemanager.importers.retromanager import game_link, parse_shelf
from gamemanager.metadata.igdb import best_match

from .conftest import FIXTURES, RETRO_LOGIN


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
    assert set(titles) == {"Paper Comet", "Dungeon Ledger", "Unscraped Thing", "Crystal Fathom"}
    comet = titles["Paper Comet"]
    assert comet.external_id == "snes/Paper Comet (Demo).sfc"
    assert comet.platform == "Super Nintendo"
    assert comet.year == 1994
    assert titles["Unscraped Thing"].year is None
    # Opens the Library page with the game selected, as RetroManager's own links do
    assert comet.store_url == "http://retromanager.test/?system=snes&game=.%2FPaper+Comet+%28Demo%29.sfc"
    assert titles["Crystal Fathom"].store_url == (
        "http://retromanager.test/?system=psx&game=.%2FCrystal+Fathom%2FCrystal+Fathom.m3u"
    )


def test_retromanager_skips_entries_without_a_rom(service):
    titles = {i.title for i in service.importer("retro").fetch(ImportOptions())}
    assert "Lost Entry" not in titles


def test_retromanager_link_round_trips():
    from urllib.parse import parse_qs, urlsplit

    url = game_link("http://retromanager.test/", "psx", "Crystal Fathom/Crystal Fathom.m3u")
    query = parse_qs(urlsplit(url).query)
    assert query == {"system": ["psx"], "game": ["./Crystal Fathom/Crystal Fathom.m3u"]}


def test_retromanager_login_needs_a_profile(service):
    RETRO_LOGIN["on"] = True
    with pytest.raises(ImporterError) as err:
        service.importer("retro").fetch(ImportOptions())
    assert err.value.auth and "RETROMANAGER_PROFILE" in str(err.value)


def test_retromanager_login_as_player(service):
    RETRO_LOGIN["on"] = True
    service.config.env["RETROMANAGER_PROFILE"] = "Player One"
    assert len(service.importer("retro").fetch(ImportOptions())) == 4


def test_retromanager_login_admin_pin(service):
    RETRO_LOGIN["on"] = True
    service.config.env["RETROMANAGER_PROFILE"] = "Admin"
    service.config.env["RETROMANAGER_PIN"] = "0000"
    with pytest.raises(ImporterError) as err:
        service.importer("retro").fetch(ImportOptions())
    assert err.value.auth and "PIN" in str(err.value)
    service.config.env["RETROMANAGER_PIN"] = "4242"
    assert len(service.importer("retro").fetch(ImportOptions())) == 4


def test_retromanager_unknown_profile(service):
    RETRO_LOGIN["on"] = True
    service.config.env["RETROMANAGER_PROFILE"] = "Nobody"
    with pytest.raises(ImporterError) as err:
        service.importer("retro").fetch(ImportOptions())
    assert err.value.auth


def test_retromanager_saved_file(service):
    service.config.env["RETROMANAGER_URL"] = ""
    service.config.env["RETROMANAGER_EXPORT_FILE"] = str(FIXTURES / "retromanager_shelf.json")
    items = service.importer("retro").fetch(ImportOptions())
    assert len(items) == 4
    assert all(i.store_url is None for i in items)
    service.config.env["RETROMANAGER_URL"] = "http://retromanager.test"
    assert all(i.store_url for i in service.importer("retro").fetch(ImportOptions()))


def test_retromanager_rejects_other_json():
    with pytest.raises(ImporterError):
        parse_shelf({"games": []})
    with pytest.raises(ImporterError):
        parse_shelf([])
    with pytest.raises(ImporterError):
        parse_shelf({"success": False, "error": "boom"})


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
