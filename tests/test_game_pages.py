"""Game-page details from IGDB (release date, genres, rating, similar games)
and the Library's genre, release and rating filters. Made-up games only."""

from __future__ import annotations

import httpx
import pytest

from gamemanager.importers.base import ImportedItem
from gamemanager.library import day, in_decade
from gamemanager.metadata.igdb import META_VERSION, to_metadata
from tests import conftest


def meta(service, game_id, **kw):
    base = dict(igdb_id=None, year=None, genre=None, developer=None, description=None, cover_url=None, dlc=[])
    base.update(kw)
    service.library.set_metadata(game_id, **base)


@pytest.fixture
def games(service):
    service.library.apply_import(
        "gog",
        [
            ImportedItem("a", "Starfall Drift"),
            ImportedItem("b", "Hollow Lantern"),
            ImportedItem("c", "Velvet Circuit"),
            ImportedItem("d", "Ember Rally"),
        ],
    )
    g = {x.title: x for x in service.library.all_games()}
    meta(
        service,
        g["Starfall Drift"].id,
        igdb_id=501,
        year=2021,
        genre="Shooter",
        release_date="2021-03-09",
        genres=["Shooter", "Indie"],
        rating=88.4,
        rating_count=1234,
        similar=[(502, "Hollow Lantern"), (999, "Nebula Garden")],
        version=META_VERSION,
    )
    meta(service, g["Hollow Lantern"].id, igdb_id=502, year=2014, genres=["Adventure", "Indie"], rating=71.0)
    meta(service, g["Velvet Circuit"].id, igdb_id=503, year=1994, genres=["Racing"])
    return {x.title: x for x in service.library.all_games()}


def test_to_metadata_reads_new_fields():
    m = to_metadata(
        {
            "id": 7,
            "name": "Nebula Garden",
            "first_release_date": 1615248000,
            "genres": [{"name": "Shooter"}, {"name": "Indie"}],
            "total_rating": 88.437,
            "total_rating_count": 42,
            "similar_games": [{"id": 8, "name": "Starfall Drift"}, {"id": "bad", "name": "x"}, {"id": 9}],
        }
    )
    assert m.release_date == "2021-03-09" and m.year == 2021
    assert m.genres == ["Shooter", "Indie"] and m.genre == "Shooter"
    assert m.rating == 88.4 and m.rating_count == 42
    assert m.similar == [(8, "Starfall Drift")]
    empty = to_metadata({"id": 1, "total_rating": "high"})
    assert empty.rating is None and empty.rating_count is None and empty.similar == []


def test_game_page_shows_details(client, games):
    sd = games["Starfall Drift"]
    page = client.get(f"/game/{sd.id}").text
    assert "9 Mar 2021" in page
    assert "Genres" in page and "/?genre=Indie" in page
    assert ">88<" in page and "1,234 ratings" in page
    # Similar games: one in the library links to it, the other to "Do I own it?".
    assert "Similar games" in page and "1 of 2 in your library" in page
    assert f"/game/{games['Hollow Lantern'].id}" in page or f"game={games['Hollow Lantern'].id}" in page
    assert "/check?q=Nebula+Garden" in page


def test_igdb_off_is_explained(client, service):
    service.library.apply_import("gog", [ImportedItem("x", "Quiet Meridian")])
    g = service.library.all_games()[0]
    page = client.get(f"/game/{g.id}").text
    assert "to see them" in page and "Similar games" not in page and "<dt>Rating</dt>" not in page


def test_filters_and_sorts(client, service, games):
    lib = service.library
    all_games = lib.all_games()

    def titles(**kw):
        return [g.title for g in lib.search(all_games, **kw)]

    assert titles(genre="indie") == ["Hollow Lantern", "Starfall Drift"]
    assert titles(decade="1990") == ["Velvet Circuit"]
    assert titles(decade="unknown") == ["Ember Rally"]
    assert titles(rating=80) == ["Starfall Drift"]
    assert titles(sort="rating") == ["Starfall Drift", "Hollow Lantern", "Ember Rally", "Velvet Circuit"]
    assert titles(sort="oldest") == ["Velvet Circuit", "Hollow Lantern", "Starfall Drift", "Ember Rally"]
    assert lib.genre_counts(all_games)[0] == ("Indie", 2)

    page = client.get("/?genre=Indie&rating=70").text
    assert "Hollow Lantern" in page and "Velvet Circuit" not in page and "Clear filters" in page
    assert '<option value="Indie" selected>' in page and '<option value="70" selected>' in page
    # Nonsense values are ignored.
    page = client.get("/?decade=1066&rating=abc").text
    assert "Velvet Circuit" in page and "Ember Rally" in page


def test_day_and_decade_helpers():
    assert day("2021-03-09") == "9 Mar 2021" and day("soon") == "soon"
    assert in_decade(1979, "older") and not in_decade(1980, "older")
    assert in_decade(2019, "2010") and not in_decade(2020, "2010") and not in_decade(None, "2010")


def test_old_matches_are_asked_again_by_id(service, monkeypatch):
    service.config.save_values({"IGDB_CLIENT_ID": "FAKE-id", "IGDB_CLIENT_SECRET": "FAKE-secret"})
    service.library.apply_import("gog", [ImportedItem("q", "Quiet Meridian")])
    gid = service.library.all_games()[0].id
    # Matched by an older GameManager, before ratings were fetched.
    service.db.execute("UPDATE games SET igdb_id = 72, metadata_at = datetime('now') WHERE id = ?", (gid,))
    seen = []

    def igdb(request: httpx.Request) -> httpx.Response:
        seen.append(request.content.decode())
        return httpx.Response(
            200,
            json=[
                {
                    "id": 72,
                    "name": "Quiet Meridian: Lost Shore",
                    "total_rating": 64.0,
                    "genres": [{"name": "Puzzle"}],
                }
            ],
        )

    monkeypatch.setitem(conftest.EXTRA_HANDLERS, "api.igdb.com", igdb)
    assert service.fetch_metadata() == 1
    assert any("where id = 72" in q for q in seen) and not any("search" in q for q in seen)
    g = service.library.get(gid)
    assert g.rating == 64.0 and g.genres == ["Puzzle"]
    # Done: not asked again.
    seen.clear()
    service.fetch_metadata()
    assert not seen
