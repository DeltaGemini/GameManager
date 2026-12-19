"""'What should I play?'. Made-up games only."""

from __future__ import annotations

import pytest

from gamemanager import pick
from gamemanager.importers.base import ImportedItem


@pytest.fixture
def games(service):
    lib = service.library
    lib.apply_import(
        "gog",
        [
            ImportedItem("a", "Starfall Drift", genre="Racing"),
            ImportedItem("b", "Hollow Lantern", genre="Adventure, Puzzle"),
            ImportedItem("w", "Ashen Choir", status="wishlist", genre="Racing"),
        ],
    )
    lib.apply_import("psn", [ImportedItem("p", "Frostbound Saga", platform="PS5", genre="RPG")])
    return {g.title: g for g in lib.all_games()}


def test_filters(service, games):
    all_ = service.library.all_games()
    titles = lambda f: sorted(g.title for g in all_ if pick.matches(g, f))  # noqa: E731
    assert titles(pick.Filters()) == ["Frostbound Saga", "Hollow Lantern", "Starfall Drift"]  # wishlist never
    assert titles(pick.Filters(src="psn")) == ["Frostbound Saga"]
    assert titles(pick.Filters(genre="puzzle")) == ["Hollow Lantern"]
    assert titles(pick.Filters(system="PC")) == ["Hollow Lantern", "Starfall Drift"]
    service.library.set_play_status(games["Starfall Drift"].id, "played")
    all_ = service.library.all_games()
    assert "Starfall Drift" not in titles(pick.Filters())  # finished games are left out by default
    assert "Starfall Drift" in titles(pick.Filters(status=""))
    assert titles(pick.Filters(status="played")) == ["Starfall Drift"]
    cid = service.library.add_collection("Co-op")
    service.library.set_collections(games["Hollow Lantern"].id, {cid})
    all_ = service.library.all_games()
    assert titles(pick.Filters(col=cid)) == ["Hollow Lantern"]


def test_choose_skips_the_last_pick(service, games):
    all_ = service.library.all_games()
    f = pick.Filters(system="PC")
    first = games["Starfall Drift"].id
    chosen, pool = pick.choose(all_, f, skip=first, rng=lambda xs: xs[0])
    assert pool == 2 and chosen.title == "Hollow Lantern"
    only, _ = pick.choose(all_, pick.Filters(src="psn"), skip=games["Frostbound Saga"].id)
    assert only.title == "Frostbound Saga"  # nothing else to pick: the same one again
    assert pick.choose(all_, pick.Filters(src="steam")) == (None, 0)


def test_options(service, games):
    opts = pick.options(service.library.all_games())
    assert ("psn", "PlayStation") in opts["sources"]
    assert opts["genres"] == ["Adventure", "Puzzle", "Racing", "RPG"]
    assert "PC" in opts["systems"]


def test_page(client, games):
    page = client.get("/pick").text
    assert "What should I play?" in page and "3 games to pick from" in page
    r = client.get("/pick", params={"go": "1", "src": "psn"}).text
    assert "Frostbound Saga" in r and "Pick another" in r
    r = client.get("/pick", params={"go": "1", "src": "steam"}).text  # not a store you have: ignored
    assert "Tonight, try" in r
    r = client.get("/pick", params={"go": "1", "status": "played"}).text
    assert "No owned game matches" in r
    assert 'href="/pick"' in client.get("/").text
