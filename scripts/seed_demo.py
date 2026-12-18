"""Fill a database with made-up sample games, for trying the UI.

Usage: python scripts/seed_demo.py /tmp/gamemanager-demo.db
Every title, studio and store entry below is fictional.
"""

from __future__ import annotations

import sys

from gamemanager.db import Database
from gamemanager.importers.base import ImportedItem
from gamemanager.importers.retromanager import game_link
from gamemanager.library import Library

STEAM = [
    ("1001", "Starfall Drift", 2019),
    ("1002", "Hollow Lantern", 2021),
    ("1005", "Moss and Mortar", 2020),
    ("1012", "Last Ember Keep", 2015),
    ("1015", "Skyline Sprint: Definitive Edition", 2019),
    ("1017", "Velvet Circuit", 2024),
    ("1019", "CORAL KINGDOM", 2022),
    ("1022", "Cobalt Frontier Gold", 2014),
]
STEAM_WISH = [("1023", "Ashen Choir", 2025)]
STEAM_DLC = [
    ("2001", "Hollow Lantern: Sunken Bells", "1002"),
    ("2002", "Last Ember Keep: Embers of the North", "1012"),
]
RETRO = [
    ("snes/Paper Comet.sfc", "Paper Comet", "Super Nintendo", 1994),
    ("gb/Dungeon Ledger.gb", "Dungeon Ledger", "Game Boy", 1991),
    ("psx/Crystal Fathom/Crystal Fathom.m3u", "Crystal Fathom", "PlayStation", 1997),
    ("nes/Pixel Brigade.nes", "Pixel Brigade", "NES", 1989),
]
MANUAL = [
    ("Hollow Lantern", "switch"),
    ("Orbit Gardeners", "switch"),
    ("Coral Kingdom", "switch"),
    ("Skyline Sprint", "xbox"),
    ("Cobalt Frontier", "ubi"),
    ("Frostbound Saga", "psn"),
]


def main(path: str) -> None:
    lib = Library(Database(path))
    items = [
        ImportedItem(i, t, year=y, store_url=f"https://store.example.invalid/app/{i}") for i, t, y in STEAM
    ]
    items += [ImportedItem(i, t, status="wishlist", year=y) for i, t, y in STEAM_WISH]
    items += [ImportedItem(i, t, kind="dlc", parent_external_id=p) for i, t, p in STEAM_DLC]
    lib.apply_import("steam", items)
    lib.apply_import(
        "retro",
        [
            ImportedItem(
                i,
                t,
                platform=s,
                year=y,
                store_url=game_link("https://retromanager.example.invalid", *i.split("/", 1)),
            )
            for i, t, s, y in RETRO
        ],
    )
    for title, source in MANUAL:
        lib.add_manual(title, source)
    print(f"Seeded {path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "gamemanager-demo.db")
