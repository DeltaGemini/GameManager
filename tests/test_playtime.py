"""Time played from Steam and PlayStation. Made-up games and times only."""

from __future__ import annotations

import pytest

from gamemanager.importers.psn import duration_minutes
from gamemanager.library import hours

from .conftest import CONSOLE, PSN_NPSSO


def _game(service, title):
    return next(g for g in service.library.all_games() if g.title == title)


def test_steam_hours(client, service):
    client.post("/sync/steam")
    assert _game(service, "Starfall Drift").playtime == 120
    hl = _game(service, "Hollow Lantern")
    assert hl.playtime_known and hl.unplayed
    page = client.get("/?status=unplayed").text
    assert "Hollow Lantern" in page and "Starfall Drift" not in page
    assert "Time played" in client.get(f"/game/{_game(service, 'Starfall Drift').id}").text


def test_sort_by_most_played(client, service):
    client.post("/sync/steam")
    games = service.library.search(service.library.all_games(), sort="played")
    assert games[0].title == "Starfall Drift"
    assert "Most played" in client.get("/?sort=played").text


def _connect_psn(client, service):
    service.config.env.pop("STEAM_API_KEY", None)
    client.post("/settings/connect/psn", data={"code": PSN_NPSSO})


def test_psn_hours_add_ps4_and_ps5(client, service):
    _connect_psn(client, service)
    hl = _game(service, "Hollow Lantern")
    assert hl.playtime == 10 * 60 + 30 + 105  # PS5 10h30 + PS4 1h45m30s
    assert hl.last_played == "2026-12-01 19:05:00"
    assert _game(service, "Ember Rally").playtime == 20
    assert _game(service, "Velvet Orbit").playtime == 120  # matched by name
    assert _game(service, "Tidebreaker Saga").unplayed  # bought, never played


def test_psn_time_played_failure_keeps_the_games(client, service):
    CONSOLE["psn_played_broken"] = True
    _connect_psn(client, service)
    assert service.library.all_games()
    assert "Time played skipped" in service.state("psn")["message"]
    assert not _game(service, "Hollow Lantern").playtime_known


def test_stats_and_pick(client, service):
    client.post("/sync/steam")
    page = client.get("/stats").text
    assert "Most played" in page and "2.6 h" in page  # 120 + 30 + 5 minutes
    assert "Hollow Lantern" in client.get("/pick", params={"go": "1", "status": "unplayed"}).text


@pytest.mark.parametrize(
    "value,mins",
    [("PT243H18M48S", 14598), ("PT21M18S", 21), ("PT18H", 1080), ("", 0), ("junk", 0), (None, 0)],
)
def test_duration(value, mins):
    assert duration_minutes(value) == mins


def test_hours_text():
    assert (
        hours(0) == "Not played"
        and hours(45) == "45 min"
        and hours(90) == "1.5 h"
        and hours(60 * 1204) == "1,204 h"
    )
