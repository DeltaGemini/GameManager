"""The Stats page. Made-up games only."""

from __future__ import annotations

from gamemanager.importers.base import ImportedItem
from gamemanager.stats import library_stats


def _seed(lib):
    lib.apply_import(
        "steam",
        [
            ImportedItem("1", "Starfall Drift", year=2019),
            ImportedItem("2", "Hollow Lantern", year=2021),
            ImportedItem("3", "Ashen Choir", status="wishlist"),
        ],
    )
    lib.apply_import(
        "gog", [ImportedItem("g1", "Starfall Drift", year=2019), ImportedItem("g2", "Moss and Mortar")]
    )


def test_numbers(service):
    lib = service.library
    _seed(lib)
    s = library_stats(lib.all_games())
    assert s["owned"] == 3 and s["wishlist"] == 1
    assert s["multi"] == 1 and s["multi_pct"] == 33 and s["extra"] == 1
    assert {r["key"]: r["n"] for r in s["stores"]} == {"steam": 2, "gog": 2}
    assert {r["key"]: r["n"] for r in s["decades"]} == {"2010s": 1, "2020s": 1, "Unknown": 1}
    assert s["decades"][-1]["key"] == "Unknown"
    assert s["known_year"] == 2
    assert [r["key"] for r in s["wish_stores"]] == ["steam"]
    assert s["most_copies"][0].title == "Starfall Drift"
    assert {r["key"]: r["n"] for r in s["status"]} == {"none": 3}


def test_empty_library():
    s = library_stats([])
    assert s["owned"] == 0 and s["multi_pct"] == 0 and s["stores"] == []


def test_page(client, service):
    _seed(service.library)
    page = client.get("/stats").text
    assert "Library stats" in page and "33%" in page and "By store" in page
    assert "<table" in page  # every chart is also a readable table
    assert 'href="/stats"' in client.get("/").text
