"""Linux ratings from ProtonDB: looked up after syncs, kept, shown as badges and
a filter, and switched off in Settings. Made-up games and app ids only."""

from __future__ import annotations

import httpx
import pytest

from gamemanager import protondb
from tests import conftest

SUMMARIES = {
    "910001": {"tier": "platinum", "trendingTier": "platinum", "bestReportedTier": "platinum",
               "confidence": "strong", "score": 0.9, "total": 321},
    "910002": {"tier": "gold", "trendingTier": "silver", "bestReportedTier": "platinum",
               "confidence": "good", "score": 0.7, "total": 54},
    "910003": {"tier": "borked", "trendingTier": "borked", "bestReportedTier": "bronze",
               "confidence": "low", "score": 0.1, "total": 3},
    # 910004 (CORAL KINGDOM) has no reports: ProtonDB answers 404.
    "920001": {"tier": "silver", "trendingTier": "silver", "bestReportedTier": "gold",
               "confidence": "moderate", "score": 0.5, "total": 12},
}  # fmt: skip
ASKED: list[str] = []
SEARCHED: list[str] = []
BROKEN = {"protondb": False}


def protondb_handler(request: httpx.Request) -> httpx.Response:
    if BROKEN["protondb"]:
        return httpx.Response(503)
    appid = request.url.path.rsplit("/", 1)[-1].removesuffix(".json")
    ASKED.append(appid)
    if appid in SUMMARIES:
        return httpx.Response(200, json=SUMMARIES[appid])
    return httpx.Response(404, json={})


def steam_store_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/storesearch/":
        term = request.url.params.get("term")
        SEARCHED.append(term)
        items = [
            {"type": "app", "id": 920001, "name": "Moonlit Harbor"},
            {"type": "app", "id": 920002, "name": "Moonlit Harbor II"},
        ]
        return httpx.Response(200, json={"total": 2, "items": items})
    return httpx.Response(404)


@pytest.fixture(autouse=True)
def fake_hosts():
    ASKED.clear()
    SEARCHED.clear()
    BROKEN["protondb"] = False
    conftest.EXTRA_HANDLERS["www.protondb.com"] = protondb_handler
    yield
    conftest.EXTRA_HANDLERS.pop("www.protondb.com", None)


def with_search(service):
    """Steam's store search, for games bought elsewhere (other Steam store calls still answer)."""

    def factory():
        inner = conftest.mock_client()

        def handler(request):
            if request.url.host == "store.steampowered.com" and request.url.path == "/api/storesearch/":
                return steam_store_handler(request)
            if request.url.host == "www.protondb.com":
                return protondb_handler(request)
            return inner.get(str(request.url))

        return httpx.Client(transport=httpx.MockTransport(handler))

    service.protondb._client_factory = factory


def game(service, title):
    return next(g for g in service.library.all_games() if g.title == title)


def test_sync_looks_up_steam_games_and_keeps_ratings(service):
    service.sync("steam")
    service.fetch_protondb()
    assert set(ASKED) >= {"910001", "910002", "910003", "910004"}
    lantern = game(service, "Hollow Lantern")
    assert lantern.proton.tier == "gold" and lantern.proton.trending == "silver"
    assert lantern.proton.total == 54 and lantern.proton.url == "https://www.protondb.com/app/910002"
    coral = game(service, "CORAL KINGDOM")
    assert coral.proton.appid == "910004" and coral.proton.tier is None and not coral.proton.rated
    assert service.state(protondb.PROTONDB_KEY)["status"] == "ok"
    # Asked again only once the kept rating is old.
    ASKED.clear()
    service.fetch_protondb()
    assert ASKED == []
    service.protondb.clock = lambda: protondb.time.time() + 8 * 86400
    service.fetch_protondb()
    assert "910002" in ASKED


def test_sync_all_runs_the_lookups(service):
    service.sync_all()
    assert game(service, "Starfall Drift").proton.tier == "platinum"


def test_other_pc_stores_are_matched_by_exact_title(service):
    with_search(service)
    gid = service.library.add_manual("Moonlit Harbor", "gog")
    service.library.add_manual("Nobody Made This", "epic")
    service.library.add_manual("Coral Kingdom", "switch")  # console: never asked
    service.fetch_protondb()
    moon = service.library.get(gid)
    assert moon.proton.appid == "920001" and moon.proton.tier == "silver"  # not "Moonlit Harbor II"
    nobody = game(service, "Nobody Made This")
    assert nobody.proton.appid is None and nobody.proton.tier is None
    assert "Coral Kingdom" not in SEARCHED
    # A game with no Steam match is searched again only after a month.
    SEARCHED.clear()
    service.protondb.clock = lambda: protondb.time.time() + 8 * 86400
    service.fetch_protondb()
    assert "Nobody Made This" not in SEARCHED and "Moonlit Harbor" in SEARCHED


def test_failing_protondb_stops_the_run_and_says_so(service):
    service.sync("steam")
    BROKEN["protondb"] = True
    service.library.add_manual("Extra One", "steam")
    service.fetch_protondb()
    st = service.state(protondb.PROTONDB_KEY)
    assert st["status"] == "error" and "failed in a row" in st["message"]
    assert not service.is_running(protondb.PROTONDB_KEY)


def test_badges_filter_and_game_page(client, service):
    service.sync("steam")
    service.fetch_protondb()
    page = client.get("/").text
    assert "badge linux tier-platinum" in page and "badge linux tier-gold" in page
    assert "Linux: Gold or better" in page
    gold_up = client.get("/?linux=gold").text
    assert "Starfall Drift" in gold_up and "Hollow Lantern" in gold_up
    assert "Skyline Sprint" not in gold_up and "CORAL KINGDOM" not in gold_up
    borked = client.get("/?linux=borked").text
    assert "Skyline Sprint" in borked and "Starfall Drift" not in borked
    unrated = client.get("/?linux=unrated").text
    assert "CORAL KINGDOM" in unrated and "Hollow Lantern" not in unrated
    detail = client.get(f"/game/{game(service, 'Hollow Lantern').id}").text
    assert "Runs perfectly after tweaks" in detail and "54 reports" in detail
    assert "lately Silver" in detail and "https://www.protondb.com/app/910002" in detail
    coral = client.get(f"/game/{game(service, 'CORAL KINGDOM').id}").text
    assert "No reports on ProtonDB yet" in coral


def test_console_games_never_get_a_linux_line(client, service):
    gid = service.library.add_manual("Lantern Tide", "switch")
    page = client.get(f"/game/{gid}").text
    assert "<dt>Linux</dt>" not in page
    assert "Lantern Tide" not in client.get("/?linux=unrated").text


def test_switching_off_hides_everything_and_stops_lookups(client, service):
    service.sync("steam")
    service.fetch_protondb()
    client.post("/settings/linux", data={"days": "14"})
    assert not service.protondb.enabled and service.protondb.days == 14
    page = client.get("/").text
    assert "badge linux" not in page and "Linux: Any" not in page
    # The filter is ignored while it's off.
    assert "CORAL KINGDOM" in client.get("/?linux=platinum").text
    assert "<dt>Linux</dt>" not in client.get(f"/game/{game(service, 'Hollow Lantern').id}").text
    ASKED.clear()
    service.protondb.clock = lambda: protondb.time.time() + 30 * 86400
    service.sync_all()
    assert ASKED == []
    # On again: looked up straight away.
    client.post("/settings/linux", data={"enabled": "1", "days": "7"})
    assert ASKED


def test_settings_section(client, service):
    service.sync("steam")
    service.fetch_protondb()
    page = client.get("/settings?i=linux").text
    assert "ProtonDB ratings for PC games" in page and 'href="/?linux=platinum"' in page
    assert "Look at every game again" in page
    ASKED.clear()
    client.post("/settings/linux/refresh")
    assert len(ASKED) >= 4
    client.post("/settings/linux/clear")
    assert service.protondb.counts() == {}
    assert client.post("/settings/linux/nope").status_code == 404


def test_deleting_a_game_drops_its_rating(service):
    service.sync("steam")
    service.fetch_protondb()
    gid = game(service, "Hollow Lantern").id
    service.db.execute("DELETE FROM games WHERE id = ?", (gid,))
    assert gid not in protondb.load(service.db)
