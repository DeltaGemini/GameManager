"""Undoing a duplicate merge, and the list of pairs kept separate. All data is made up."""

from gamemanager.importers.base import ImportedItem


def _pair(lib):
    lib.apply_import("steam", [ImportedItem("1", "Skyline Sprint: Definitive Edition")])
    lib.add_manual("Skyline Sprint", "xbox")
    pair = lib.duplicate_pairs()[0]
    return pair["keep"].id, pair["drop"].id


def test_undo_merge_restores_both_games(service):
    lib = service.library
    keep, drop = _pair(lib)
    db = lib.db
    co_op = lib.add_collection("Co-op")
    play_next = lib.add_collection("Play next")
    lib.set_collections(keep, {play_next})
    lib.set_collections(drop, {co_op, play_next})
    lib.set_play_status(drop, "playing")
    db.execute("INSERT INTO known_dlc(game_id, name) VALUES (?, 'Night Track')", (drop,))
    db.execute("INSERT INTO dlc_marks(game_id, key) VALUES (?, 'night track')", (drop,))
    db.execute("INSERT INTO price_alerts(game_id, target, currency) VALUES (?, 5, 'GBP')", (drop,))
    db.execute("INSERT INTO art_choices(game_id, kind, source) VALUES (?, 'cover', 'igdb')", (drop,))

    assert lib.merge(keep, drop)
    assert lib.get(drop) is None
    assert lib.get(keep).play_status == "playing"
    merges = lib.recent_merges()
    assert [(m["drop_title"], m["keep_title"]) for m in merges] == [
        ("Skyline Sprint: Definitive Edition", "Skyline Sprint")
    ]

    ok, msg = lib.undo_merge(merges[0]["id"])
    assert ok, msg
    back = lib.get(drop)
    assert back.title == "Skyline Sprint: Definitive Edition"
    assert back.sources == ["steam"]
    assert back.play_status == "playing"
    kept = lib.get(keep)
    assert kept.sources == ["xbox"]
    assert kept.play_status is None

    def col_ids(game_id):
        return {
            r[0] for r in db.query("SELECT collection_id FROM game_collections WHERE game_id = ?", (game_id,))
        }

    assert col_ids(drop) == {co_op, play_next}
    assert col_ids(keep) == {play_next}  # it had this one before the merge
    assert lib.dlc_marks(drop) == {"night track"} and lib.dlc_marks(keep) == set()
    assert db.one("SELECT target FROM price_alerts WHERE game_id = ?", (drop,))["target"] == 5
    assert db.one("SELECT 1 FROM price_alerts WHERE game_id = ?", (keep,)) is None
    assert db.one("SELECT source FROM art_choices WHERE game_id = ?", (drop,))["source"] == "igdb"

    # The pair is not offered again, but shows as kept separate and can come back.
    assert lib.duplicate_pairs() == []
    assert lib.recent_merges() == []
    sep = lib.kept_separate()
    assert [(d["a_id"], d["b_id"]) for d in sep] == [tuple(sorted((keep, drop)))]
    lib.allow_pair_again(keep, drop)
    assert lib.kept_separate() == []
    assert len(lib.duplicate_pairs()) == 1


def test_undo_survives_a_sync_and_new_id(service):
    lib = service.library
    lib.add_manual("Skyline Sprint", "xbox")
    lib.apply_import("steam", [ImportedItem("1", "Skyline Sprint: Definitive Edition")])
    pair = lib.duplicate_pairs()[0]
    keep, drop = pair["keep"].id, pair["drop"].id
    assert drop > keep
    lib.merge(keep, drop)
    # A sync after the merge must not stop the undo; here a new game takes the old number.
    lib.apply_import(
        "steam",
        [ImportedItem("1", "Skyline Sprint: Definitive Edition"), ImportedItem("2", "Orbit Gardeners")],
    )
    assert lib.get(drop).title == "Orbit Gardeners"
    ok, _ = lib.undo_merge(lib.recent_merges()[0]["id"])
    assert ok
    titles = sorted(g.title for g in lib.all_games())
    assert titles == ["Orbit Gardeners", "Skyline Sprint", "Skyline Sprint: Definitive Edition"]
    # Next sync keeps them apart.
    lib.apply_import(
        "steam",
        [ImportedItem("1", "Skyline Sprint: Definitive Edition"), ImportedItem("2", "Orbit Gardeners")],
    )
    assert len(lib.all_games()) == 3


def test_undo_refused_when_nothing_to_split(service):
    lib = service.library
    keep, drop = _pair(lib)
    lib.merge(keep, drop)
    mid = lib.recent_merges()[0]["id"]
    lib.apply_import("steam", [])  # the store stopped listing the merged-away game
    ok, msg = lib.undo_merge(mid)
    assert not ok and "no longer list" in msg
    assert lib.recent_merges() == []
    assert lib.undo_merge(mid) == (False, "That merge can no longer be undone.")


def test_undo_after_kept_game_merged_again(service):
    lib = service.library
    keep, drop = _pair(lib)
    lib.merge(keep, drop)
    first = lib.recent_merges()[0]["id"]
    third = lib.add_manual("Skyline Sprint Remix", "ubi")
    lib.merge(third, keep)  # the kept game is merged away in turn
    ok, msg = lib.undo_merge(first)
    assert not ok and "Undo that first" in msg
    # Undo the newer merge, then the first one works.
    assert lib.undo_merge(lib.recent_merges()[0]["id"])[0]
    assert lib.undo_merge(first)[0]
    assert sorted(lib.get(g).sources[0] for g in (keep, drop, third)) == ["steam", "ubi", "xbox"]


def test_duplicates_page_undo_and_suggest_again(client):
    lib = client.app.state.service.library
    keep, drop = _pair(lib)
    client.post("/duplicates/merge", data={"keep": keep, "drop": drop})
    page = client.get("/duplicates").text
    assert "Recent merges" in page and "Undo" in page
    mid = lib.recent_merges()[0]["id"]
    r = client.post("/duplicates/undo", data={"merge": mid}, follow_redirects=False)
    assert r.status_code == 303 and "Undone" in r.headers["location"].replace("+", " ")
    page = client.get("/duplicates").text
    assert "Kept separate" in page and "Suggest again" in page
    client.post("/duplicates/allow", data={"a": keep, "b": drop})
    assert len(lib.duplicate_pairs()) == 1
