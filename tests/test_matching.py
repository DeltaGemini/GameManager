from gamemanager.matching import duplicate_reason, loose_key, matches_query, strict_key


def test_strict_key_ignores_case_and_punctuation():
    assert strict_key("CORAL KINGDOM") == strict_key("Coral Kingdom")
    assert strict_key("Starfall Drift™") == "starfall drift"
    assert strict_key("Pokémon-like: Café") == "pokemon like cafe"


def test_loose_key_drops_edition_words():
    assert loose_key("Skyline Sprint: Definitive Edition") == "skyline sprint"
    assert loose_key("Cobalt Frontier Gold") == "cobalt frontier"


def test_duplicate_reason():
    assert duplicate_reason("Coral Kingdom", "CORAL KINGDOM")[0] == 98
    assert duplicate_reason("Skyline Sprint", "Skyline Sprint: Definitive Edition")[0] == 92
    assert duplicate_reason("Hollow Lantern", "Moss and Mortar") is None


def test_matches_query_all_words():
    assert matches_query("lantern hollow", "Hollow Lantern")
    assert matches_query("metroid", "Hollow Lantern", "Metroidvania")
    assert not matches_query("drift", "Hollow Lantern")


def test_sequels_are_not_duplicates():
    # Seen in a real library: GTA V on one store and GTA IV on another were offered as a 97% match.
    assert duplicate_reason("Grand Theft Auto V", "Grand Theft Auto IV: The Complete Edition") is None
    assert (
        duplicate_reason("Grand Theft Auto V Enhanced", "Grand Theft Auto IV: The Complete Edition") is None
    )
    assert duplicate_reason("Halo Wars", "Halo Wars 2") is None
    assert duplicate_reason("Mafia", "Mafia II") is None
    assert duplicate_reason("FIFA 23", "FIFA 24") is None


def test_subtitles_and_remakes_are_other_games():
    assert duplicate_reason("Assassin's Creed", "Assassin's Creed Unity") is None
    assert duplicate_reason("Final Fantasy VII", "Final Fantasy VII Remake") is None
    assert duplicate_reason("Coral Kingdom", "Coral Kingdom Demo") is None
    assert duplicate_reason("Coral Kingdom", "Coral Kingdom: Tides of Ash") is None


def test_real_duplicates_still_match():
    assert duplicate_reason("Grand Theft Auto V", "Grand Theft Auto V Enhanced")[0] == 92
    assert duplicate_reason("Grand Theft Auto V", "Grand Theft Auto 5")[0] == 96
    assert duplicate_reason("Skyline Sprint 3", "Skyline Sprint 3: Game of the Year Edition")[0] == 92
    assert duplicate_reason("Baldurs Gate 3", "Baldur's Gate 3")[0] == 90
    assert duplicate_reason("Colour Quest", "Color Quest")[0] == 85
    assert duplicate_reason("Hollow Lantern Remastered", "HOLLOW LANTERN™: REMASTERED")[0] == 98


def test_release_years_far_apart_rank_lower():
    near = duplicate_reason("Tomb Raider", "Tomb Raider", year_a=2013, year_b=2014)
    far = duplicate_reason("Tomb Raider", "Tomb Raider", year_a=1996, year_b=2013)
    assert near[0] == 98
    assert far[0] < 70 and "1996 and 2013" in far[1]
    assert duplicate_reason("Tomb Raider", "Tomb Raider (2013)", year_a=1996)[0] < 70


def test_igdb_ids_decide():
    assert duplicate_reason("Starfall Drift", "Drift: Starfall Remix", igdb_a=7, igdb_b=7)[0] == 99
    # Different IGDB ids: only an edition-name difference is still offered, and lower.
    assert duplicate_reason("Colour Quest", "Color Quest", igdb_a=1, igdb_b=2) is None
    found = duplicate_reason("Skyline Sprint", "Skyline Sprint Special Edition", igdb_a=1, igdb_b=2)
    assert found[0] < 92 and "IGDB" in found[1]
