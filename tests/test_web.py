from fastapi.testclient import TestClient

from gamemanager.web import create_app

from .conftest import FAKE_ACCOUNT, FAKE_SECRET


def test_pages_render(client):
    client.post("/sync/steam")
    client.post("/sync/retro")
    for path in [
        "/",
        "/?own=all&group=retro",
        "/check?q=hollow",
        "/duplicates",
        "/sync",
        "/settings",
        "/settings?i=retro",
        "/settings?i=meta",
        "/settings?i=psn",
        "/settings?i=switch",
        "/healthz",
    ]:
        r = client.get(path)
        assert r.status_code == 200, path
    r = client.get("/")
    assert "Hollow Lantern" in r.text and "Paper Comet" in r.text


def test_secrets_never_rendered(client):
    client.post("/sync/steam")
    client.post("/settings/test/steam")
    for path in ["/", "/sync", "/settings", "/settings?i=steam", "/settings?i=retro", "/settings?i=meta"]:
        body = client.get(path).text
        assert FAKE_SECRET not in body
        assert FAKE_ACCOUNT not in body
        assert (
            "retromanager.test" not in body or path == "/"
        )  # links to entries are fine, settings never show the address
    settings_page = client.get("/settings?i=steam").text
    assert "STEAM_API_KEY" in settings_page and "SET" in settings_page


def test_credential_states(client, service):
    service.config.env["STEAM_API_KEY"] = ""
    assert "MISSING" in client.get("/settings?i=steam").text
    service.config.env["STEAM_API_KEY"] = "wrong"
    client.post("/settings/test/steam")
    assert "EXPIRED OR REJECTED" in client.get("/settings?i=steam").text


def test_game_page_links_out(client):
    client.post("/sync/steam")
    client.post("/sync/retro")
    lib = client.app.state.service.library
    hollow = next(g for g in lib.all_games() if g.title == "Hollow Lantern")
    page = client.get(f"/game/{hollow.id}").text
    assert "https://store.steampowered.com/app/910002/" in page
    assert "Hollow Lantern: Sunken Bells" in page
    comet = next(g for g in lib.all_games() if g.title == "Paper Comet")
    assert "Open in RetroManager" in client.get(f"/game/{comet.id}").text
    assert client.get("/game/99999").status_code == 404


def test_hide_dlc_switch(client):
    client.post("/sync/steam")
    lib = client.app.state.service.library
    hollow = next(g for g in lib.all_games() if g.title == "Hollow Lantern")
    client.post("/settings/general", data={"sync_hours": "6"})
    assert "Sunken Bells" not in client.get(f"/game/{hollow.id}").text
    client.post("/settings/general", data={"sync_hours": "6", "show_dlc": "1"})
    assert "Sunken Bells" in client.get(f"/game/{hollow.id}").text


def test_check_api(client):
    client.post("/sync/steam")
    data = client.get("/api/check", params={"q": "starfall drift turbo edition"}).json()
    assert data["hits"] == [] or data["hits"][0]["title"] == "Starfall Drift"
    data = client.get("/api/check", params={"q": "starfall"}).json()
    assert data["hits"][0]["owned"] and data["hits"][0]["sources"] == ["Steam"]
    data = client.get("/api/check", params={"q": "moonlit ferry"}).json()
    assert data["none"]


def test_manual_add_and_remove(client):
    r = client.post("/manual", data={"title": "Orbit Gardeners", "source": "switch"}, follow_redirects=False)
    assert r.status_code == 303
    game_url = r.headers["location"].split("?")[0]
    page = client.get(game_url).text
    assert "Orbit Gardeners" in page and "added by hand" in page
    lib = client.app.state.service.library
    game = next(g for g in lib.all_games() if g.title == "Orbit Gardeners")
    r = client.post(f"/game/{game.id}/entries/{game.entries[0]['id']}/delete", follow_redirects=False)
    assert r.status_code == 303
    assert lib.get(game.id) is None
    assert client.post("/manual", data={"title": "X", "source": "nope"}).status_code == 400


def test_merge_via_web(client):
    lib = client.app.state.service.library
    client.post("/sync/steam")
    client.post("/manual", data={"title": "Skyline Sprint", "source": "xbox"})
    pair = lib.duplicate_pairs()[0]
    client.post("/duplicates/merge", data={"keep": pair["keep"].id, "drop": pair["drop"].id})
    assert lib.duplicate_pairs() == []
    assert lib.get(pair["keep"].id).sources == ["steam", "xbox"]


def test_settings_toggles_persist(client, service):
    client.post("/settings/integration/steam", data={"enabled": "1", "dlc": "1"})
    assert service.settings.integration("steam") == {"enabled": True, "wishlist": False, "dlc": True}


def test_outside_network_refused(env):
    import ipaddress

    from gamemanager.config import DEFAULT_ALLOWED_NETWORKS, load_config, parse_networks
    from gamemanager.db import Database
    from gamemanager.netguard import client_allowed
    from gamemanager.sync import SyncService

    # Documentation-only address ranges stand in for "home" and "internet".
    cfg = load_config({**env, "GM_ALLOWED_NETWORKS": "198.51.100.0/24"})
    app = create_app(cfg, SyncService(cfg, Database(":memory:")))
    with TestClient(app, client=("203.0.113.7", 5000)) as outside:
        assert outside.get("/").status_code == 403
    with TestClient(app, client=("198.51.100.7", 5000)) as home:
        assert home.get("/").status_code == 200

    defaults = parse_networks(DEFAULT_ALLOWED_NETWORKS)
    home_addr = str(next(ipaddress.ip_network("192.168.0.0/16").hosts()))
    assert client_allowed(home_addr, defaults)
    assert client_allowed("127.0.0.1", defaults)
    assert not client_allowed("203.0.113.7", defaults)
    assert not client_allowed(None, defaults)


def test_cross_site_post_refused(client):
    r = client.post("/settings/general", data={"sync_hours": "0"}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403
    r = client.post(
        "/settings/general",
        data={"sync_hours": "1"},
        headers={"origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r.status_code == 303


def _post(client, headers):
    return client.post("/sync/all", headers=headers, follow_redirects=False)


def test_browser_form_post_from_own_page_is_allowed(client):
    # What Chromium sends for a form on GameManager's own page reached on a LAN
    # address with a mapped port (the original bug: Referrer-Policy no-referrer
    # made browsers send "Origin: null", so every sync was refused).
    headers = {
        "host": "198.51.100.20:5001",
        "origin": "http://198.51.100.20:5001",
        "sec-fetch-site": "same-origin",
    }
    assert _post(client, headers).status_code == 303
    # Older browsers without Sec-Fetch-Site: Origin matches Host on any port or hostname.
    for host in ("198.51.100.20:5001", "gamebox.lan:5001", "gamebox.lan", "[fd00::20]:5001"):
        assert _post(client, {"host": host, "origin": f"http://{host}"}).status_code == 303
    # Default ports written or left out are the same origin.
    assert _post(client, {"host": "gamebox.lan:80", "origin": "http://gamebox.lan"}).status_code == 303
    # A same-origin page with a Referer but no Origin.
    assert (
        _post(client, {"host": "gamebox.lan:5001", "referer": "http://gamebox.lan:5001/sync"}).status_code
        == 303
    )


def test_post_through_a_reverse_proxy_is_allowed(client):
    headers = {
        "host": "gamemanager:8080",
        "origin": "https://games.lan",
        "x-forwarded-host": "games.lan",
        "x-forwarded-proto": "https",
    }
    assert _post(client, headers).status_code == 303


def test_cross_site_posts_are_refused(client):
    for headers in (
        {"host": "gamebox.lan:5001", "origin": "http://evil.example", "sec-fetch-site": "cross-site"},
        {"host": "gamebox.lan:5001", "origin": "http://gamebox.lan:5001", "sec-fetch-site": "cross-site"},
        {"host": "gamebox.lan:5001", "origin": "http://other.lan:5001", "sec-fetch-site": "same-site"},
        {"host": "gamebox.lan:5001", "origin": "http://evil.example"},
        {"host": "gamebox.lan:5001", "origin": "http://gamebox.lan:5002"},
        {"host": "gamebox.lan:5001", "origin": "null"},
    ):
        r = _post(client, headers)
        assert r.status_code == 403, headers
        assert "did not come from a GameManager page" in r.text


def test_refusal_is_json_for_scripts(client):
    r = client.post("/sync/all", headers={"origin": "http://evil.example", "accept": "application/json"})
    assert r.status_code == 403
    assert r.json() == {"ok": False, "error": r.json()["error"]}
    assert "GameManager page" in r.json()["error"]


def test_referrer_policy_keeps_origin_on_own_form_posts(client):
    # "no-referrer" makes browsers send "Origin: null" on same-site form posts.
    assert client.get("/").headers["referrer-policy"] == "same-origin"


def test_security_headers(client):
    r = client.get("/")
    assert r.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_library_shows_chosen_game_beside_the_list(client):
    client.post("/sync/steam")
    lib = client.app.state.service.library
    hollow = next(g for g in lib.all_games() if g.title == "Hollow Lantern")
    page = client.get("/", params={"game": hollow.id}).text
    assert 'class="game-item' in page and 'aria-current="true"' in page
    assert "https://store.steampowered.com/app/910002/" in page
    assert 'data-close-href="/"' in page
    # The game's own address is the same view
    assert 'id="gd-title"' in client.get(f"/game/{hollow.id}").text
    # An unknown game is ignored on the library, and a 404 on its own page
    assert "Choose a game" in client.get("/", params={"game": 99999}).text


def test_covers_view_and_links_keep_filters(client):
    client.post("/sync/steam")
    page = client.get("/", params={"view": "covers", "own": "all"}).text
    assert 'class="cover-grid"' in page
    assert "view=covers" in page and "own=all" in page
    assert 'class="games"' not in page
    # An unknown view falls back to the list
    assert 'class="games"' in client.get("/", params={"view": "nonsense"}).text
