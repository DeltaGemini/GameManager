"""RetroManager, Nintendo and SteamGridDB art, and picking pictures by hand.
All titles, ids, keys and pictures are made up."""

import io

import pytest
from PIL import Image

from gamemanager.art import sources
from gamemanager.art.service import NO_PICTURE
from gamemanager.importers.base import ImportedItem

from . import conftest

ORIGIN = {"origin": "http://testserver"}


def game(service, title):
    return next(g for g in service.library.all_games(kind=None) if g.title == title)


def sync_retro(client):
    r = client.post("/sync/retro", headers=ORIGIN)
    assert r.status_code == 200


# ---------------------------------------------------------- RetroManager
def test_retro_picture_paths_are_checked():
    images = sources.retro_images(
        {
            "box2d": "./snes/box2d/A.png",
            "fanart": "/etc/passwd",
            "wheel": "snes/wheel/../../../secret.png",
            "screenshot": "http://elsewhere.test/x/y.png",
            "screenshottitle": "snes/titles/A.png",
        }
    )
    assert images == {"cover": "rm:snes/box2d/A.png", "screenshot_2": "rm:snes/titles/A.png"}
    assert sources.safe_media_path("snes/box2d") is None  # not <system>/<folder>/<file>


def test_retro_games_use_retromanagers_own_pictures(client, service):
    sync_retro(client)
    service.fetch_art()
    comet = game(service, "Paper Comet")
    assert {k for k, _ in comet.pictures} == {"cover", "hero", "logo"}
    assert {p.source for p in comet.pictures.values()} == {"retro"}
    assert comet.art_credits == ["RetroManager"]
    # Fetched from RetroManager's media API, signed in; the bad "image" path was never asked for.
    assert "/api/media/snes/box2d/Paper Comet (USA).png" in conftest.RETRO_MEDIA
    assert not any("passwd" in p for p in conftest.RETRO_MEDIA)
    # Nothing went to the internet for it, and the cookie went nowhere else.
    assert not any("retromanager" in u for u in conftest.PICTURE_REQUESTS)
    assert client.get(comet.cover_src).status_code == 200


def test_retro_kinds_follow_retromanagers_own_choices():
    """Box art for the cover (never the title screen), the screenshot behind the
    details when there's no fan art, as RetroManager's game panel shows it, and
    the Mix, RetroManager's default picture, as the landscape picture."""
    images = sources.retro_images(
        {
            "box3d": "snes/box3d/A.png",
            "thumbnail": "snes/screenshottitle/A.png",
            "screenshot": "snes/screenshot/A.png",
            "screenshottitle": "snes/screenshottitle/A.png",
            "mix": "snes/mix/A.png",
            "marquee": "snes/marquee/A.png",
        }
    )
    assert images == {
        "cover": "rm:snes/box3d/A.png",
        "hero": "rm:snes/screenshot/A.png",
        "logo": "rm:snes/marquee/A.png",
        "header": "rm:snes/mix/A.png",
        "screenshot_1": "rm:snes/screenshot/A.png",
        "screenshot_2": "rm:snes/screenshottitle/A.png",
    }
    # Only a Mix and a title screen: the Mix is the cover, as RetroManager's panel shows it.
    only = sources.retro_images({"thumbnail": "snes/screenshottitle/A.png", "image": "snes/mix/A.png"})
    assert only["cover"] == "rm:snes/mix/A.png"


def _retro_games(monkeypatch, change):
    real = conftest.load_fixture

    def load(name):
        data = real(name)
        if name == "retromanager_games.json":
            change(data["snes"]["games"][0])
        return data

    monkeypatch.setattr(conftest, "load_fixture", load)


def _cover_url(service, g):
    return service.db.one("SELECT source_url FROM art WHERE game_id = ? AND kind = 'cover'", (g.id,))[0]


def test_new_box_art_in_retromanager_replaces_the_kept_one(client, service, monkeypatch):
    sync_retro(client)
    service.fetch_art()
    comet = game(service, "Paper Comet")
    assert _cover_url(service, comet) == "rm:snes/box2d/Paper Comet (USA).png"
    # Re-scraped in RetroManager: the box is now a JPEG.
    _retro_games(monkeypatch, lambda g: g.update(box2d="snes/box2d/Paper Comet (USA).jpg"))
    sync_retro(client)
    service.fetch_art()
    assert _cover_url(service, comet) == "rm:snes/box2d/Paper Comet (USA).jpg"
    assert game(service, "Paper Comet").picture("cover").source == "retro"


def test_kept_retro_picture_stays_while_retromanager_is_unreachable(client, service, monkeypatch):
    sync_retro(client)
    service.fetch_art()
    comet = game(service, "Paper Comet")
    _retro_games(monkeypatch, lambda g: g.update(box2d="snes/box2d/Paper Comet (USA).jpg"))
    sync_retro(client)
    service.config.save_values({"RETROMANAGER_PROFILE": "nobody"})  # sign-in now fails
    service.fetch_art()
    assert _cover_url(service, comet) == "rm:snes/box2d/Paper Comet (USA).png"
    assert game(service, "Paper Comet").picture("cover").source == "retro"


def test_retro_picture_removed_in_retromanager_is_dropped(client, service, monkeypatch):
    sync_retro(client)
    service.fetch_art()
    assert game(service, "Paper Comet").picture("logo").source == "retro"

    def no_logo(g):
        g.pop("wheel")

    _retro_games(monkeypatch, no_logo)
    sync_retro(client)
    service.fetch_art()
    logo = game(service, "Paper Comet").picture("logo")
    assert logo is None or logo.source != "retro"


def test_hand_picked_none_is_kept_when_retromanager_changes(client, service, monkeypatch):
    sync_retro(client)
    service.fetch_art()
    comet = game(service, "Paper Comet")
    service.art.pick(comet.id, "cover", NO_PICTURE)
    _retro_games(monkeypatch, lambda g: g.update(box2d="snes/box2d/Paper Comet (USA).jpg"))
    sync_retro(client)
    service.fetch_art()
    assert game(service, "Paper Comet").picture("cover") is None


def test_retromanager_on_the_home_network_is_allowed(client, service):
    """RetroManager is on the LAN, which the internet guard refuses for every other source."""
    service.config.save_values({"RETROMANAGER_URL": "http://retromanager.lan:5000"})
    sync_retro(client)
    service.fetch_art()
    assert game(service, "Paper Comet").picture("cover").source == "retro"


def test_retro_pictures_can_be_switched_off(client, service):
    client.post("/settings/art", data={"enabled": "1", "screenshots": "1"}, headers=ORIGIN)
    sync_retro(client)
    service.fetch_art()
    assert game(service, "Paper Comet").pictures == {}
    assert conftest.RETRO_MEDIA == []


def test_retro_sign_in_failure_skips_retromanager_for_the_run(client, service):
    sync_retro(client)
    service.config.save_values({"RETROMANAGER_PROFILE": "nobody"})
    service.fetch_art()
    assert game(service, "Paper Comet").pictures == {}
    assert conftest.RETRO_MEDIA == []


def test_other_sources_may_not_offer_home_network_pictures(service):
    service.library.apply_import(
        "steam", [ImportedItem("910001", "Starfall Drift", images={"cover": "rm:snes/box2d/A.png"})]
    )
    service.art.download()
    assert game(service, "Starfall Drift").pictures == {}
    assert conftest.RETRO_MEDIA == []


# -------------------------------------------------------------- Nintendo
def test_switch_games_get_nintendo_art_and_details(service):
    service.library.add_manual("Lantern Tide", "switch")
    service.fetch_art()
    g = game(service, "Lantern Tide")
    assert conftest.NINTENDO_SEARCHES == ["Lantern Tide"]
    assert g.picture("cover").source == "switch"
    assert g.picture("header").source == "switch"
    assert "LanternTide_image500w" in service.db.one("SELECT source_url FROM art WHERE kind = 'cover'")[0]
    assert g.genre == "Puzzle, Adventure" and g.year == 2020
    assert g.description == "Guide made-up lanterns across a fictional sea."
    assert g.developer is None  # Nintendo names the publisher, not the developer
    assert g.art_credits == ["Nintendo"]


def test_nintendo_never_takes_a_sequel():
    docs = sources.nintendo_docs(conftest.load_fixture("nintendo_search.json"))
    from gamemanager.matching import best_title_match

    assert best_title_match("Lantern Tide", docs, name=lambda d: d["title"])["title"] == "Lantern Tide"
    assert best_title_match("Lantern Tide 3", docs, name=lambda d: d["title"]) is None


def test_nintendo_can_be_switched_off(client, service):
    client.post("/settings/art", data={"enabled": "1", "retro": "1"}, headers=ORIGIN)
    service.library.add_manual("Lantern Tide", "switch")
    service.fetch_art()
    assert conftest.NINTENDO_SEARCHES == []


# ----------------------------------------------------------- SteamGridDB
def set_sgdb_key(service, key=conftest.SGDB_KEY):
    service.config.save_values({"STEAMGRIDDB_API_KEY": key})


def test_steamgriddb_is_off_without_a_key(service):
    service.library.add_manual("Quiet Meridian", "ubi")
    service.fetch_art()
    assert conftest.SGDB_REQUESTS == []
    assert game(service, "Quiet Meridian").pictures == {}


def test_steamgriddb_fills_what_nothing_else_has(service):
    set_sgdb_key(service)
    service.library.add_manual("Quiet Meridian", "ubi")
    service.fetch_art()
    g = game(service, "Quiet Meridian")
    assert {k for k, _ in g.pictures} == {"cover", "hero", "logo"}
    assert g.art_credits == ["SteamGridDB"]
    assert service.db.one("SELECT sgdb_id FROM games WHERE id = ?", (g.id,))[0] == 502  # not the sequel
    # Asked once; not again on the next run.
    asked = len(conftest.SGDB_REQUESTS)
    service.db.execute("UPDATE games SET art_checked_at = NULL")
    service.fetch_art()
    assert len(conftest.SGDB_REQUESTS) == asked


def test_steamgriddb_is_last_and_uses_the_steam_app_id(client, service):
    set_sgdb_key(service)
    client.post("/sync/steam", headers=ORIGIN)
    service.fetch_art()
    drift = game(service, "Starfall Drift")
    # Steam has every kind, so SteamGridDB was never asked about this game.
    assert {p.source for p in drift.pictures.values()} == {"steam"}
    assert "games/steam/910001" not in conftest.SGDB_REQUESTS
    # The wishlisted game Steam has no logo for gets SteamGridDB's, found by app id.
    ashen = game(service, "Ashen Choir")
    assert ashen.picture("cover").source == "steam"
    assert "games/steam/910010" in conftest.SGDB_REQUESTS


def test_rejected_steamgriddb_key_is_shown_and_skipped(client, service):
    set_sgdb_key(service, "FAKE-wrong-key")
    service.library.add_manual("Quiet Meridian", "ubi")
    service.library.add_manual("Starfall Drift", "ubi")
    service.fetch_art()
    assert len(conftest.SGDB_REQUESTS) == 1  # gave up for the run after the first refusal
    page = client.get("/settings?i=art").text
    assert "REJECTED" in page and "FAKE-wrong-key" not in page


def test_steamgriddb_key_saved_and_tested_in_settings(client, service):
    page = client.get("/settings?i=art").text
    assert "STEAMGRIDDB_API_KEY" in page and "NOT SET" in page
    r = client.post(
        "/settings/art/key", data={"STEAMGRIDDB_API_KEY": conftest.SGDB_KEY, "action": "test"}, headers=ORIGIN
    )
    assert "Connection works" in r.text
    assert conftest.SGDB_KEY not in r.text
    assert service.config.source("STEAMGRIDDB_API_KEY") == "settings"
    assert "SET · WORKS" in client.get("/settings?i=art").text
    r = client.post("/settings/art/key", data={"clear": "1", "action": "save"}, headers=ORIGIN)
    assert not service.config.has("STEAMGRIDDB_API_KEY")


# -------------------------------------------------------- pick by hand
def two_source_game(service):
    lib = service.library
    lib.apply_import(
        "steam",
        [
            ImportedItem(
                "910001",
                "Starfall Drift",
                images={
                    "cover": "https://shared.akamai.steamstatic.com/store_item_assets/a.jpg",
                    "screenshot_1": "https://shared.akamai.steamstatic.com/store_item_assets/s1.jpg",
                },
            )
        ],
    )
    lib.apply_import(
        "gog",
        [
            ImportedItem(
                "1001",
                "Starfall Drift",
                images={
                    "cover": "https://images.gog-statics.com/c.jpg",
                    "screenshot_1": "https://images.gog-statics.com/s1.jpg",
                    "screenshot_2": "https://images.gog-statics.com/s2.jpg",
                },
            )
        ],
    )
    service.art.download()
    return game(service, "Starfall Drift")


def test_change_pictures_page_lists_each_sources_offer(client, service):
    g = two_source_game(service)
    page = client.get(f"/game/{g.id}/art").text
    assert "Change pictures" in page and "AUTOMATIC: STEAM" in page
    assert f"/game/{g.id}/art/preview?source=gog&amp;kind=cover" in page
    assert "gog-statics" not in page  # pictures only ever come from GameManager
    r = client.get(f"/game/{g.id}/art/preview?source=gog&kind=cover")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert max(Image.open(io.BytesIO(r.content)).size) <= 480
    # Only addresses a source offered are fetched; nothing from the browser.
    assert client.get(f"/game/{g.id}/art/preview?source=epic&kind=cover").status_code == 404
    assert client.get(f"/game/{g.id}/art/preview?source=gog&kind=passwd").status_code == 404
    assert f'href="/game/{g.id}/art"' in client.get(f"/?game={g.id}").text


def test_picked_picture_is_kept_after_clearing(client, service):
    g = two_source_game(service)
    r = client.post(f"/game/{g.id}/art/pick", data={"kind": "cover", "source": "gog"}, headers=ORIGIN)
    assert "Now using GOG" in r.text and "PICKED BY HAND: GOG" in r.text
    assert game(service, "Starfall Drift").picture("cover").source == "gog"
    client.post("/settings/art/clear", headers=ORIGIN)
    service.art.download()
    assert game(service, "Starfall Drift").picture("cover").source == "gog"

    client.post(f"/game/{g.id}/art/auto", data={"kind": "cover"}, headers=ORIGIN)
    assert game(service, "Starfall Drift").picture("cover").source == "steam"


def test_pick_screenshots_and_no_picture(client, service):
    g = two_source_game(service)
    assert [p.source for p in game(service, "Starfall Drift").screenshots] == ["steam"]
    client.post(f"/game/{g.id}/art/pick", data={"kind": "screenshot", "source": "gog"}, headers=ORIGIN)
    assert [p.source for p in game(service, "Starfall Drift").screenshots] == ["gog", "gog"]
    client.post(f"/game/{g.id}/art/pick", data={"kind": "cover", "source": NO_PICTURE}, headers=ORIGIN)
    assert game(service, "Starfall Drift").picture("cover") is None
    service.db.execute("UPDATE games SET art_checked_at = NULL")
    service.art.download()
    assert game(service, "Starfall Drift").picture("cover") is None


def test_pick_refuses_unknown_things(client, service):
    g = two_source_game(service)
    r = client.post(f"/game/{g.id}/art/pick", data={"kind": "cover", "source": "epic"}, headers=ORIGIN)
    assert "no such picture" in r.text
    assert (
        client.post(f"/game/{g.id}/art/pick", data={"kind": "x", "source": "gog"}, headers=ORIGIN).status_code
        == 400
    )
    assert (
        client.post(
            "/game/9999/art/pick", data={"kind": "cover", "source": "gog"}, headers=ORIGIN
        ).status_code
        == 404
    )


@pytest.fixture
def igdb_on(service):
    service.config.save_values({"IGDB_CLIENT_ID": "FAKE-id", "IGDB_CLIENT_SECRET": "FAKE-secret"})


def test_wrong_game_search_again(client, service, igdb_on):
    set_sgdb_key(service)
    gid = service.library.add_manual("Quiet Meridian", "ubi")
    page = client.get(f"/game/{gid}/art?q=Quiet Meridian").text
    assert "Quiet Meridian: Lost Shore" in page and "(2010)" in page
    assert "SteamGridDB" in page and 'value="503"' in page
    r = client.post(
        f"/game/{gid}/art/match", data={"source": "igdb", "match_id": "72", "q": "x"}, headers=ORIGIN
    )
    assert "Now using IGDB" in r.text
    g = game(service, "Quiet Meridian")
    assert f"/game/{gid}/art/preview?source=igdb&amp;kind=hero" in client.get(f"/game/{gid}/art").text
    r = client.post(f"/game/{gid}/art/pick", data={"kind": "hero", "source": "igdb"}, headers=ORIGIN)
    assert game(service, "Quiet Meridian").picture("hero").source == "igdb"
    assert g.id == gid
    r = client.post(
        f"/game/{gid}/art/match", data={"source": "steamgriddb", "match_id": "503"}, headers=ORIGIN
    )
    assert "Now using SteamGridDB" in r.text
    assert "fake-503-grids" in service.db.one("SELECT sgdb_images FROM games WHERE id = ?", (gid,))[0]
