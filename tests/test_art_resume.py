"""An art run cut short by a container restart carries on, without fetching
again what it already saved. All games and pictures are made up."""

import functools

from gamemanager.sync import ART_KEY, SyncService

from . import conftest

ORIGIN = {"origin": "http://testserver"}


def restarted(service):
    """A new GameManager on the same database and data folder, as after Compose Up."""
    svc = SyncService(service.config, service.db, client_factory=conftest.mock_client)
    svc.art.resolver = conftest.public_resolver
    svc.art.sleep = lambda seconds: None
    return svc


def saved_urls(service):
    return {r["source_url"] for r in service.db.query("SELECT source_url FROM art")}


def stop_after_first_picture(service):
    save = service.art_store.save

    def save_then_stop(*args, **kwargs):
        picture = save(*args, **kwargs)
        service._stop.set()  # as when Docker stops the container
        return picture

    service.art_store.save = save_then_stop


def test_stopped_run_is_marked_interrupted_and_resumes_after_restart(service):
    service.sync("steam")
    stop_after_first_picture(service)
    service.fetch_art()

    state = service.state(ART_KEY)
    assert state["status"] == "interrupted"
    assert "carries on when it starts again" in state["message"]
    left = service.art.pending()
    assert left > 0
    first = saved_urls(service)
    assert first

    conftest.PICTURE_REQUESTS.clear()
    again = restarted(service)
    assert again.art_interrupted()
    assert again.resume_art() is True
    assert again.art.pending() == 0
    assert again.state(ART_KEY)["status"] == "ok"
    # Pictures saved before the restart were kept and never fetched again.
    assert first <= saved_urls(again)
    assert not first & set(conftest.PICTURE_REQUESTS)


def test_hard_kill_leaves_running_and_is_picked_up(client, service):
    service.sync("steam")
    service.mark(ART_KEY, "running", "Started earlier.")  # killed before it could say more
    page = client.get("/settings?i=art").text
    assert "Cut short when GameManager was stopped" in page

    again = restarted(service)
    assert again.resume_art() is True
    assert again.art.pending() == 0
    assert not again.art_interrupted()
    assert again.resume_art() is False  # nothing left to carry on with


def test_interrupted_run_is_shown_in_settings(client, service):
    service.sync("steam")
    stop_after_first_picture(service)
    service.fetch_art()
    service._stop.clear()
    page = client.get("/settings?i=art").text
    assert "Stopped part way." in page
    assert "carries on when it starts again" in page


def test_resume_does_nothing_when_art_is_switched_off(client, service):
    client.post("/settings/art", data={}, headers=ORIGIN)
    service.mark(ART_KEY, "running", "Started earlier.")
    assert service.resume_art() is False
    assert service.state(ART_KEY)["status"] == "never"
    assert conftest.PICTURE_REQUESTS == []


def test_finished_run_is_not_resumed(service):
    service.sync("steam")
    service.fetch_art()
    assert service.state(ART_KEY)["status"] == "ok"
    assert restarted(service).resume_art() is False


def test_one_run_keeps_going_past_a_batch(service):
    service.sync("steam")
    games = service.db.one("SELECT COUNT(*) AS n FROM games")["n"]
    assert games > 1
    service.art.collect = functools.partial(service.art.collect, limit=1)
    service.art.download = functools.partial(service.art.download, limit=1)
    service.fetch_art()
    assert service.art.pending() == 0
    assert "wait for the next run" not in service.state(ART_KEY)["message"]


def test_half_written_pictures_are_removed_on_start(service, tmp_path):
    media = tmp_path / "data" / "media"
    (media / "5").mkdir(parents=True)
    (media / "5" / "cover.webp").write_bytes(b"kept")
    (media / "5" / "cover.part").write_bytes(b"half")
    (media / "5" / "cover-thumb.123.456.part").write_bytes(b"half")
    (media / "_previews" / "ab").mkdir(parents=True)
    (media / "_previews" / "ab" / "abc.part").write_bytes(b"half")
    service.start()
    service.stop(wait=0)
    assert (media / "5" / "cover.webp").read_bytes() == b"kept"
    assert list(media.rglob("*.part")) == []


def test_screenshots_stopped_part_way_are_finished_not_fetched_again(service):
    service.sync("steam")
    service.fetch_art()
    row = service.db.one(
        "SELECT game_id, source_url FROM art WHERE kind = 'screenshot' AND n = 2 AND source = 'steam'"
    )
    assert row is not None
    game_id = row["game_id"]
    # As if the container stopped after the first screenshot was saved.
    service.art_store.path(game_id, "screenshot", 2).unlink()
    service.db.execute("DELETE FROM art WHERE game_id = ? AND kind = 'screenshot' AND n = 2", (game_id,))
    service.db.execute("UPDATE games SET art_checked_at = NULL WHERE id = ?", (game_id,))
    first = service.db.one(
        "SELECT source_url FROM art WHERE game_id = ? AND kind = 'screenshot' AND n = 1", (game_id,)
    )["source_url"]

    conftest.PICTURE_REQUESTS.clear()
    service.fetch_art()
    assert row["source_url"] in conftest.PICTURE_REQUESTS
    assert first not in conftest.PICTURE_REQUESTS
    assert service.art_store.path(game_id, "screenshot", 2).is_file()
