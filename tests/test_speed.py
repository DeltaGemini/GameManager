"""A big library stays quick. All titles are made up."""

import httpx

from gamemanager import web
from gamemanager.importers.base import ImportedItem


def fill(service, n: int) -> None:
    items = [
        ImportedItem(external_id=str(i), title=f"Fictional Game {i:04d}", status="owned") for i in range(n)
    ]
    service.library.apply_import("steam", items)


def test_library_is_drawn_a_page_at_a_time(client, service):
    fill(service, web.PAGE + 30)
    page = client.get("/").text
    assert page.count('class="game-item') == web.PAGE
    assert "Show 30 more" in page
    assert f"/?n={2 * web.PAGE}#g-" in page

    more = client.get(f"/?n={2 * web.PAGE}").text
    assert more.count('class="game-item') == web.PAGE + 30
    assert "more</a>" not in more

    # Choosing a game past the first page draws enough to show it.
    last = service.library.search(service.library.all_games())[-1]
    chosen = client.get(f"/?game={last.id}").text
    assert f'id="g-{last.id}"' in chosen
    # Changing a filter starts at the top again.
    assert 'href="/?own=wish"' in client.get(f"/?n={2 * web.PAGE}").text


def test_duplicate_badge_is_kept_until_the_games_change(client, service, monkeypatch):
    lib = service.library
    lib.add_manual("Fictional Quest", "gog")
    lib.add_manual("Fictional Quest: Deluxe Edition", "steam")
    assert lib.duplicate_count() == 1

    calls = []
    real = lib.duplicate_pairs
    monkeypatch.setattr(lib, "duplicate_pairs", lambda: calls.append(1) or real())
    client.get("/")
    client.get("/sync")
    assert calls == []  # nothing changed: the kept answer is used

    pair = real()[0]
    lib.keep_separate(pair["keep"].id, pair["drop"].id)
    assert lib.duplicate_count() == 0 and calls == [1]
    lib.add_manual("Fictional Quest Remastered", "epic")
    assert lib.duplicate_count() == 2


def test_pages_build_no_web_clients(client, service):
    made = []
    real = service._client_factory

    def counting() -> httpx.Client:
        made.append(1)
        return real()

    service._client_factory = counting
    for path in ("/", "/sync", "/settings", "/settings?i=gog"):
        assert client.get(path).status_code == 200
    assert made == []
