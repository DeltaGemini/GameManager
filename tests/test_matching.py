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
