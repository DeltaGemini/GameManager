import pytest

from gamemanager.importers.base import ImporterError, ImportOptions
from gamemanager.importers.retromanager import base_address, parse_export
from gamemanager.importers.steam import STEAM64_BASE, parse_account
from gamemanager.metadata.igdb import best_match

from . import conftest
from .conftest import FAKE_ADMIN, FAKE_PIN, FIXTURES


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


def test_retromanager_api(service):
    items = service.importer("retro").fetch(ImportOptions())
    titles = {i.title: i for i in items}
    # The entry whose ROM is gone, and the empty system, are skipped.
    assert set(titles) == {"Paper Comet", "Dungeon Ledger", "Crystal Fathom"}
    comet = titles["Paper Comet"]
    assert comet.year == 1994
    assert comet.platform == "Super Nintendo"
    assert comet.external_id == "snes/Paper Comet (USA).sfc"
    assert comet.store_url == "http://retromanager.test/?system=snes&game=.%2FPaper%20Comet%20%28USA%29.sfc"


def test_retromanager_login_needed(service):
    service.config.env["RETROMANAGER_PROFILE"] = ""
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert exc.value.auth and "RETROMANAGER_PROFILE" in str(exc.value)


def test_retromanager_test_connection(service):
    assert service.importer("retro").test() == "Connection works. 4 systems visible."


def test_retromanager_export_file(service):
    service.config.env["RETROMANAGER_URL"] = ""
    service.config.env["RETROMANAGER_EXPORT_FILE"] = str(FIXTURES / "retromanager_export.json")
    items = service.importer("retro").fetch(ImportOptions())
    assert [(i.external_id, i.title, i.year) for i in items] == [
        ("snes/Paper Comet (USA).sfc", "Paper Comet", 1994),
        ("gb/Dungeon Ledger.gb", "Dungeon Ledger", 1991),
    ]
    assert all(i.store_url is None for i in items)
    with pytest.raises(ImporterError):
        parse_export({"unexpected": True})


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


def test_parse_account_forms():
    # Every form of the same made-up account: STEAM64_BASE + 22202.
    acct = str(STEAM64_BASE + 22202)
    assert parse_account(acct) == (acct, None)
    assert parse_account(f"https://steamcommunity.com/profiles/{acct}/") == (acct, None)
    assert parse_account("STEAM_0:0:11101") == (acct, None)
    assert parse_account("[U:1:22202]") == (acct, None)
    assert parse_account("22202") == (acct, None)
    assert parse_account("https://steamcommunity.com/id/fictional-player") == (None, "fictional-player")
    assert parse_account("fictional-player") == (None, "fictional-player")
    assert parse_account("not a steam id!") == (None, None)


def test_steam_vanity_name_is_resolved(service):
    service.config.env["STEAM_ACCOUNT_ID"] = "https://steamcommunity.com/id/fictional-player/"
    items = service.importer("steam").fetch(ImportOptions(wishlist=False))
    assert len(items) == 4


def test_steam_unknown_vanity_name(service):
    service.config.env["STEAM_ACCOUNT_ID"] = "nobody-by-this-name"
    with pytest.raises(ImporterError) as exc:
        service.importer("steam").fetch(ImportOptions())
    assert exc.value.auth and "STEAM_ACCOUNT_ID" in str(exc.value)


def test_steam_400_explains_account_id(service):
    service.config.env["STEAM_ACCOUNT_ID"] = str(STEAM64_BASE + 99)
    with pytest.raises(ImporterError) as exc:
        service.importer("steam").fetch(ImportOptions())
    assert "HTTP 400" in str(exc.value) and "STEAM_ACCOUNT_ID" in str(exc.value)
    assert conftest.FAKE_SECRET not in str(exc.value)


def test_steam_quoted_values_work(service):
    service.config.env["STEAM_API_KEY"] = f'"{conftest.FAKE_SECRET}"'
    service.config.env["STEAM_ACCOUNT_ID"] = f"'{conftest.FAKE_ACCOUNT}' "
    assert len(service.importer("steam").fetch(ImportOptions(wishlist=False))) == 4


def test_steam_wishlist_failure_keeps_owned_games(service, monkeypatch):
    monkeypatch.setattr(conftest, "STEAM_WISHLIST_BROKEN", True)
    ok, msg = service.sync("steam")
    assert ok
    assert "Wishlist skipped" in msg
    assert len(service.library.all_games()) == 4


def test_retromanager_base_address():
    assert base_address("http://retromanager.test:5000/shelf?x=1") == "http://retromanager.test:5000"
    assert base_address("retromanager.test:5000") == "http://retromanager.test:5000"
    assert base_address("  ") == ""


def test_retromanager_url_with_page_path_still_works(service):
    service.config.env["RETROMANAGER_URL"] = "http://retromanager.test/shelf"
    assert len(service.importer("retro").fetch(ImportOptions())) == 3


def test_retromanager_web_page_explained(service):
    service.config.env["RETROMANAGER_URL"] = "http://webpage.test:8080"
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert "web page" in str(exc.value) and "RETROMANAGER_URL" in str(exc.value)


def test_retromanager_redirect_explained(service):
    service.config.env["RETROMANAGER_URL"] = "http://redirect.test"
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert "redirects" in str(exc.value)


# --------------------------------------------------------- RetroManager PINs
def _as_admin(service, pin=""):
    service.config.env["RETROMANAGER_PROFILE"] = FAKE_ADMIN
    service.config.env["RETROMANAGER_PIN"] = pin


def test_retromanager_pin_profile_signs_in_with_pin(service):
    _as_admin(service, FAKE_PIN)
    assert service.importer("retro").test() == "Connection works. 4 systems visible."
    assert len(service.importer("retro").fetch(ImportOptions())) == 3


def test_retromanager_pin_needed(service):
    _as_admin(service)
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert exc.value.auth and "asks for a PIN" in str(exc.value) and "RETROMANAGER_PIN" in str(exc.value)


def test_retromanager_wrong_pin(service):
    _as_admin(service, "9999")
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert exc.value.auth and "did not accept the PIN" in str(exc.value)
    assert "9999" not in str(exc.value)


def test_retromanager_too_many_wrong_pins():
    from gamemanager.importers.retromanager import pin_problem

    err = pin_problem({"error": "Too many wrong PINs. Try again in 42 seconds."}, pin_sent=True)
    assert err.auth and "too many wrong PINs" in str(err) and "42 seconds" in str(err)


def test_retromanager_unknown_profile(service):
    service.config.env["RETROMANAGER_PROFILE"] = "nobody-here"
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert exc.value.auth and "no profile with that name" in str(exc.value)


def test_retromanager_pin_without_profile(service):
    service.config.env["RETROMANAGER_PROFILE"] = ""
    service.config.env["RETROMANAGER_PIN"] = FAKE_PIN
    with pytest.raises(ImporterError) as exc:
        service.importer("retro").fetch(ImportOptions())
    assert exc.value.auth and "no profile" in str(exc.value)
