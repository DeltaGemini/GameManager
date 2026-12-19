"""Pictures and details from the stores. All titles, ids and pictures are made up."""

import io
import json

import httpx
import pytest
from PIL import Image

from gamemanager.art import sources
from gamemanager.art.fetch import FetchError, check_public, download
from gamemanager.art.store import ArtError, to_webp
from gamemanager.importers.base import ImportedItem, ImportOptions

from . import conftest
from .conftest import picture, public_resolver


def steam_game(service, title="Starfall Drift"):
    return next(g for g in service.library.all_games() if g.title == title)


# ------------------------------------------------------------------ fetch
def test_only_internet_addresses_are_fetched():
    check_public("https://cdn.example.test/a.jpg", public_resolver)
    with pytest.raises(FetchError):
        check_public("https://router.lan/admin", public_resolver)
    with pytest.raises(FetchError):
        check_public("file:///etc/passwd", public_resolver)
    with pytest.raises(FetchError):
        check_public("https://127.0.0.1/x.jpg", lambda h, p: ["127.0.0.1"])


def test_redirect_to_home_network_is_refused():
    def handler(request):
        if request.url.host == "cdn.example.test":
            return httpx.Response(302, headers={"location": "http://router.lan/secret.jpg"})
        return httpx.Response(200, content=picture())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(FetchError, match="home network"):
        download(client, "https://cdn.example.test/a.jpg", resolver=public_resolver)


def test_download_refuses_pages_and_huge_files():
    def handler(request):
        if request.url.path == "/page":
            return httpx.Response(200, text="<html>no</html>", headers={"content-type": "text/html"})
        return httpx.Response(200, content=picture())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(FetchError, match="didn't send a picture"):
        download(client, "https://cdn.example.test/page", resolver=public_resolver)
    with pytest.raises(FetchError, match="too large"):
        download(client, "https://cdn.example.test/a.jpg", resolver=public_resolver, max_bytes=100)
    assert download(client, "//cdn.example.test/a.jpg", resolver=public_resolver)[:3] == b"\xff\xd8\xff"


def test_pictures_are_resized_to_webp():
    data, w, h = to_webp(picture(1200, 1800), "cover")
    assert (w, h) == (600, 900)
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    small, w, h = to_webp(picture(300, 450), "cover")
    assert (w, h) == (300, 450)  # never enlarged
    with pytest.raises(ArtError):
        to_webp(b"not a picture at all", "cover")


# ---------------------------------------------------------------- sources
def test_steam_picture_addresses():
    images = sources.steam_images(
        620620,
        {"asset_url_format": "steam/apps/620620/${FILENAME}?t=9", "library_capsule": "library_600x900.jpg"},
    )
    assert images["cover"] == (
        "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/620620/library_600x900.jpg?t=9"
    )
    assert images["logo"].endswith("/steam/apps/620620/logo.png")
    assert "hero" not in images
    assert sources.steam_images("not-a-number", {}) == {}


def test_gog_and_epic_readers():
    details, pictures = sources.gog_details(conftest.load_fixture("gog_v2_game.json"))
    assert details == {
        "description": "Ring the copper bells. A fictional game.",
        "genre": "Puzzle, Adventure",
        "developer": "Bellfoundry Games",
        "year": 2019,
    }
    assert pictures["cover"] == "https://images.gog-statics.com/0a1b2c3d_glx_vertical_cover.jpg"
    assert pictures["screenshot_1"].endswith("fake-copper-ss1_1600.jpg")
    epic = sources.epic_images(
        [
            {"type": "Thumbnail", "url": "https://cdn1.epicgames.com/thumb.jpg"},
            {"type": "DieselGameBoxTall", "url": "https://cdn1.epicgames.com/tall.jpg"},
            {"type": "DieselGameBox", "url": "https://cdn1.epicgames.com/wide.jpg"},
        ]
    )
    assert epic == {
        "cover": "https://cdn1.epicgames.com/tall.jpg",
        "hero": "https://cdn1.epicgames.com/wide.jpg",
    }


def test_steam_importer_offers_pictures_and_details(service):
    items = {i.external_id: i for i in service.importer("steam").fetch(ImportOptions(wishlist=True))}
    drift = items["910001"]
    assert drift.images["cover"].endswith("/steam/apps/910001/library_600x900.jpg?t=1")
    assert drift.images["hero"].endswith("/steam/apps/910001/a1b2c3/library_hero.jpg?t=1")
    assert drift.description == 'Drift between "fictional" stars.'
    assert drift.developer == "Made-up Studio"
    assert items["910010"].images["cover"].endswith("/910010/library_600x900.jpg")


# ------------------------------------------------------------- whole run
def test_sync_all_keeps_pictures_and_store_details(client, service):
    client.post("/sync/all")
    g = steam_game(service)
    # Details from the store page fill the empty fields.
    assert g.genre == "Racing, Indie"
    assert g.year == 2021
    assert g.description == 'Drift between "fictional" stars.'  # from the import, not replaced
    kinds = {k for k, _ in g.pictures}
    assert kinds == {"cover", "hero", "logo", "header", "screenshot"}
    assert {p.source for p in g.pictures.values()} == {"steam"}
    assert len(g.screenshots) == 2
    assert g.cover_src.startswith(f"/media/{g.id}/cover?v=")

    r = client.get(g.cover_src)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/webp"
    assert "immutable" in r.headers["cache-control"]
    assert Image.open(io.BytesIO(r.content)).size == (600, 900)

    # The list's rows ask for a small copy of the cover, made once.
    thumb = client.get(g.cover_thumb_src)
    assert thumb.status_code == 200 and "immutable" in thumb.headers["cache-control"]
    assert Image.open(io.BytesIO(thumb.content)).size == (120, 180)
    assert g.cover_thumb_src.replace("&", "&amp;") in client.get("/").text

    page = client.get(f"/?game={g.id}").text
    assert "gd-hero" in page and "Pictures from Steam" in page and "Screenshot 1 of Starfall Drift" in page

    # A wishlisted game whose logo Steam doesn't have just goes without one.
    ashen = steam_game(service, "Ashen Choir")
    assert ("cover", 0) in ashen.pictures and ("logo", 0) not in ashen.pictures

    # Nothing is downloaded twice on the next run.
    before = len(conftest.PICTURE_REQUESTS)
    client.post("/sync/all")
    assert len(conftest.PICTURE_REQUESTS) == before


def test_media_route_refuses_unknown_things(client):
    assert client.get("/media/1/passwd").status_code == 404
    assert client.get("/media/1/cover").status_code == 404
    assert client.get("/media/1/screenshot?n=99").status_code == 404


def test_store_pictures_come_before_igdb(service):
    lib = service.library
    lib.apply_import(
        "steam",
        [
            ImportedItem(
                external_id="910001",
                title="Starfall Drift",
                images={"cover": "https://shared.akamai.steamstatic.com/store_item_assets/a.jpg"},
            )
        ],
    )
    manual = lib.add_manual("Quiet Meridian", "ubi")
    drift = steam_game(service)
    igdb = {
        "cover": "https://images.igdb.com/igdb/image/upload/t_cover_big_2x/fake.jpg",
        "hero": "https://images.igdb.com/igdb/image/upload/t_1080p/fake-art.jpg",
    }
    for game_id in (drift.id, manual):
        lib.set_metadata(
            game_id,
            igdb_id=1,
            year=None,
            genre="From IGDB",
            developer=None,
            description=None,
            cover_url=None,
            dlc=[],
            images=igdb,
        )
    service.art.download()
    drift, meridian = lib.get(drift.id), lib.get(manual)
    assert drift.picture("cover").source == "steam"
    assert drift.picture("hero").source == "igdb"  # Steam offered no hero
    assert meridian.picture("cover").source == "igdb"
    assert meridian.art_credits == ["IGDB"]


def test_missing_picture_falls_through_to_next_source(service):
    lib = service.library
    lib.apply_import(
        "steam",
        [
            ImportedItem(
                "910001",
                "Starfall Drift",
                images={"cover": "https://shared.akamai.steamstatic.com/missing.jpg"},
            )
        ],
    )
    lib.apply_import(
        "gog",
        [ImportedItem("1001", "Starfall Drift", images={"cover": "https://images.gog-statics.com/c.jpg"})],
    )
    service.art.download()
    assert steam_game(service).picture("cover").source == "gog"


def test_gog_details_fetched_from_public_catalogue(service):
    service.library.apply_import("gog", [ImportedItem("1001", "Copper Saints")])
    service.art.collect()
    service.art.download()
    g = steam_game(service, "Copper Saints")
    assert g.developer == "Bellfoundry Games" and g.year == 2019
    assert g.picture("cover").source == "gog"
    assert g.picture("logo") and g.picture("hero") and len(g.screenshots) == 1


def test_screenshots_can_be_switched_off(client, service):
    client.post("/settings/art", data={"enabled": "1"}, headers={"origin": "http://testserver"})
    client.post("/sync/all")
    assert steam_game(service).screenshots == []


def test_art_switched_off_fetches_nothing(client, service):
    client.post("/settings/art", data={}, headers={"origin": "http://testserver"})
    client.post("/sync/all")
    assert steam_game(service).pictures == {}
    assert conftest.PICTURE_REQUESTS == []


def test_art_settings_page_and_clear(client, service, tmp_path):
    client.post("/sync/all")
    page = client.get("/settings?i=art").text
    assert "Art and details" in page and "pictures," in page
    assert service.art_store.usage()[0] > 0
    r = client.post("/settings/art/clear", headers={"origin": "http://testserver"})
    assert r.status_code == 200
    assert service.art_store.usage() == (0, 0)
    assert not (tmp_path / "data" / "media").exists()


def test_merge_looks_again_and_prunes_old_folder(client, service, tmp_path):
    client.post("/sync/all")
    service.library.apply_import("gog", [ImportedItem("1001", "Copper Saints")])
    service.fetch_art()
    a, b = steam_game(service), steam_game(service, "Copper Saints")
    assert (tmp_path / "data" / "media" / str(b.id)).is_dir()
    service.library.merge(a.id, b.id)
    service.fetch_art()
    assert not (tmp_path / "data" / "media" / str(b.id)).exists()
    merged = service.library.get(a.id)
    assert merged.picture("cover").source == "steam"


def test_entries_keep_offered_pictures(service):
    lib = service.library
    lib.apply_import(
        "steam", [ImportedItem("910001", "Starfall Drift", images={"cover": "https://x.test/a.jpg"})]
    )
    row = service.db.one("SELECT images FROM entries WHERE external_id = '910001'")
    assert json.loads(row["images"]) == {"cover": "https://x.test/a.jpg"}


# ------------------------------------------------------------- Epic, IGDB
def test_epic_pictures_from_catalog_and_wishlist(client, service):
    from .test_store_logins import connect_epic

    connect_epic(client)
    games = {g.title: g for g in service.library.all_games(kind=None)}
    harbor = games["Lumen Harbor"]
    assert harbor.description == "Keep the made-up lighthouse lit."
    images = json.loads(harbor.entries[0]["images"])
    assert images == {
        "cover": "https://cdn1.epicgames.com/fake/harbor-tall.jpg",
        "hero": "https://cdn1.epicgames.com/fake/harbor-wide.jpg",
        "logo": "https://cdn1.epicgames.com/fake/harbor-logo.png",
    }
    vessel = json.loads(games["Vessel of Nine"].entries[0]["images"])
    assert vessel == {"cover": "https://cdn1.epicgames.com/fake/vessel-tall.jpg"}
    service.art.download()
    harbor = service.library.get(harbor.id)
    assert {k for k, _ in harbor.pictures} == {"cover", "hero", "logo"}
    assert harbor.art_credits == ["Epic"]


def test_igdb_offers_pictures_and_skips_sequels():
    from gamemanager.metadata.igdb import best_match, to_metadata

    meta = to_metadata(
        {
            "id": 7,
            "name": "Glass Orchard",
            "cover": {"image_id": "co1abc"},
            "artworks": [{"image_id": "ar9xyz"}],
            "screenshots": [{"image_id": f"sc{i}"} for i in range(6)],
        }
    )
    assert meta.images["cover"].endswith("/t_cover_big_2x/co1abc.jpg")
    assert meta.images["hero"].endswith("/t_1080p/ar9xyz.jpg")
    assert sorted(k for k in meta.images if k.startswith("screenshot_")) == [
        f"screenshot_{i}" for i in range(1, 5)
    ]
    # "Glass Orchard 2" isn't "Glass Orchard", and "Part II" is "Part 2".
    assert best_match("Glass Orchard", [{"id": 1, "name": "Glass Orchard 2"}]) is None
    assert best_match("Glass Orchard II", [{"id": 2, "name": "Glass Orchard 2"}]).igdb_id == 2


def test_igdb_only_fills_empty_details(service):
    service.library.apply_import("steam", [ImportedItem("910001", "Starfall Drift", genre="Racing")])
    g = steam_game(service)
    service.library.set_metadata(
        g.id,
        igdb_id=5,
        year=1999,
        genre="Puzzle",
        developer="Someone Else",
        description="From IGDB",
        cover_url=None,
        dlc=[],
    )
    g = steam_game(service)
    assert (g.genre, g.year, g.developer, g.description) == ("Racing", 1999, "Someone Else", "From IGDB")


def test_pages_only_load_pictures_from_gamemanager(client, service):
    r = client.get("/")
    assert "img-src 'self' data:;" in r.headers["content-security-policy"]
    service.library.apply_import("steam", [ImportedItem("910001", "Starfall Drift")])
    g = steam_game(service)
    service.library.set_metadata(
        g.id,
        igdb_id=1,
        year=None,
        genre=None,
        developer=None,
        description=None,
        cover_url="https://images.igdb.com/igdb/image/upload/t_cover_big/old.jpg",
        dlc=[],
    )
    assert "images.igdb.com" not in client.get(f"/?game={g.id}").text
