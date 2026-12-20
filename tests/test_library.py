from gamemanager.importers.base import ImportedItem


def titles(lib, **kw):
    return sorted(g.title for g in lib.search(lib.all_games(), **kw))


def test_sync_creates_games_and_status(service):
    ok, msg = service.sync("steam")
    assert ok, msg
    lib = service.library
    assert titles(lib) == [
        "CORAL KINGDOM",
        "Hollow Lantern",
        "Skyline Sprint: Definitive Edition",
        "Starfall Drift",
    ]
    assert titles(lib, own="wish") == ["Ashen Choir"]
    hollow = next(g for g in lib.all_games() if g.title == "Hollow Lantern")
    dlc = lib.dlc_for(hollow.id)
    assert dlc == [
        {
            "name": "Hollow Lantern: Sunken Bells",
            "key": "hollow lantern sunken bells",
            "kind": "DLC",
            "owned": False,
            "wishlist": True,
            "state": "wishlist",
            "by_hand": False,
            "sources": ["steam"],
        }
    ]
    assert service.state("steam")["status"] == "ok"


def test_same_title_from_two_sources_is_one_game(service):
    service.sync("steam")
    service.library.add_manual("Coral Kingdom", "switch")
    coral = [g for g in service.library.all_games() if g.title.lower() == "coral kingdom"]
    assert len(coral) == 1
    assert coral[0].sources == ["steam", "switch"]


def test_removed_from_source_disappears_but_manual_stays(service):
    lib = service.library
    lib.apply_import("steam", [ImportedItem("1", "Velvet Circuit"), ImportedItem("2", "Moss and Mortar")])
    lib.add_manual("Orbit Gardeners", "steam")
    res = lib.apply_import("steam", [ImportedItem("1", "Velvet Circuit")])
    assert res.removed == 1
    assert titles(lib) == ["Orbit Gardeners", "Velvet Circuit"]


def test_duplicates_merge_and_keep_separate(service):
    lib = service.library
    lib.apply_import(
        "steam",
        [ImportedItem("1", "Skyline Sprint: Definitive Edition"), ImportedItem("2", "Cobalt Frontier Gold")],
    )
    lib.add_manual("Skyline Sprint", "xbox")
    lib.add_manual("Cobalt Frontier", "ubi")
    pairs = lib.duplicate_pairs()
    assert len(pairs) == 2
    sky = next(p for p in pairs if "Skyline" in p["keep"].title)
    assert sky["keep"].title == "Skyline Sprint"
    assert lib.merge(sky["keep"].id, sky["drop"].id)
    merged = lib.get(sky["keep"].id)
    assert merged.sources == ["steam", "xbox"]
    # The merge sticks across the next sync.
    lib.apply_import(
        "steam",
        [ImportedItem("1", "Skyline Sprint: Definitive Edition"), ImportedItem("2", "Cobalt Frontier Gold")],
    )
    assert lib.get(sky["keep"].id).sources == ["steam", "xbox"]
    cob = lib.duplicate_pairs()[0]
    lib.keep_separate(cob["keep"].id, cob["drop"].id)
    assert lib.duplicate_pairs() == []


def test_check_finds_owned_ignoring_edition_and_suggests(service):
    service.sync("steam")
    lib = service.library
    hits, _ = lib.check("skyline sprint")
    assert [h.title for h in hits] == ["Skyline Sprint: Definitive Edition"]
    hits, suggest = lib.check("hollo lanter")
    assert hits == [] and suggest[0].title == "Hollow Lantern"
    hits, _ = lib.check("ashen choir")
    assert hits[0].wishlist_only


def test_filters(service):
    service.sync("steam")
    service.sync("retro")
    lib = service.library
    assert titles(lib, group="retro") == ["Crystal Fathom", "Dungeon Ledger", "Paper Comet"]
    assert titles(lib, sources=["retro"], q="comet") == ["Paper Comet"]
    assert titles(lib, q="game boy") == ["Dungeon Ledger"]
    comet = next(g for g in lib.all_games() if g.title == "Paper Comet")
    assert (comet.developer, comet.genre, comet.system) == ("Starbit", "Platform", "Super Nintendo")


def test_disabled_integration_does_not_sync(service):
    service.settings.set_integration("steam", enabled=False)
    ok, msg = service.sync("steam")
    assert not ok and "off" in msg
    assert service.library.all_games() == []


def test_wishlist_toggle_off(service):
    service.settings.set_integration("steam", wishlist=False)
    service.sync("steam")
    assert titles(service.library, own="wish") == []


def test_auth_error_recorded(service):
    service.config.env["STEAM_API_KEY"] = "wrong"
    ok, _ = service.sync("steam")
    assert not ok
    assert service.state("steam")["status"] == "auth_error"


def test_duplicates_skip_sequels_across_stores(service):
    lib = service.library
    lib.apply_import("steam", [ImportedItem("1", "Cobalt Frontier IV: The Complete Edition")])
    lib.add_manual("Cobalt Frontier V", "epic")
    lib.add_manual("Cobalt Frontier V Enhanced", "xbox")
    pairs = lib.duplicate_pairs()
    assert [(p["keep"].title, p["drop"].title) for p in pairs] == [
        ("Cobalt Frontier V", "Cobalt Frontier V Enhanced")
    ]


def test_retromanager_chips_show_the_system(service):
    service.sync("retro")
    lib = service.library
    by_title = {g.title: g for g in lib.all_games()}
    assert [c["text"] for c in by_title["Paper Comet"].chips] == ["RM - SNES"]
    assert by_title["Paper Comet"].owned_chips == by_title["Paper Comet"].chips
    # Owned on a second system: one chip each, in order.
    game = by_title["Paper Comet"]
    service.db.execute(
        "INSERT INTO entries(game_id, source, external_id, title, status, platform) "
        "VALUES (?, 'retro', 'megadrive/Paper Comet.md', 'Paper Comet', 'owned', 'Sega Mega Drive')",
        (game.id,),
    )
    again = service.library.get(game.id)
    assert [c["text"] for c in again.chips] == ["RM - MD", "RM - SNES"]


def test_retromanager_entry_without_a_system_keeps_the_plain_chip(service):
    service.sync("retro")
    game = next(g for g in service.library.all_games() if g.title == "Paper Comet")
    service.db.execute("UPDATE entries SET external_id = 'Paper Comet.sfc' WHERE game_id = ?", (game.id,))
    assert [c["text"] for c in service.library.get(game.id).chips] == ["RETRO"]


def test_chips_and_check_use_rm_system_names(client):
    client.post("/sync/retro")
    assert "RM - SNES" in client.get("/?own=all&group=retro").text
    hit = client.get("/api/check", params={"q": "paper comet"}).json()["hits"][0]
    assert hit["sources"] == ["RM - SNES"]
