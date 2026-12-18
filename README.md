# GameManager

A self-hosted, browse-only library of every game you own, across PC stores,
consoles and RetroManager. It runs in Docker on a home server, so the library
is there even when the gaming PC is off.

GameManager never launches games. It shows what you own and where, links out
to each store page and to the matching RetroManager entry, and answers
"Do I own this?" while you shop.

## What it does (phase 1)

- **Library**: a cover grid with search, and filters for owned or wishlist,
  PC stores, consoles or retro, and individual sources.
- **Game page**: store badges with links out, release year, developer,
  description, DLC and expansions (owned or not), and which store entries were
  merged into it.
- **Do I own it?**: a quick search that ignores edition names
  ("Definitive Edition", "Gold") and suggests close matches.
- **Duplicates**: the same game bought on two stores, or sold under an edition
  name, is offered for merging. Merges survive later syncs.
- **Sync**: each integration's status, last sync and a "Sync now" button, plus
  a form to add games by hand (Switch, discs, anything without an importer).
- **Settings**: every integration in one place. Credentials are shown only as
  SET, MISSING or EXPIRED OR REJECTED, never their values. Per-integration
  switches for enabled, wishlist and DLC; general switches for showing DLC,
  IGDB metadata and the auto-sync schedule.

| Integration | Phase 1 | How |
| --- | --- | --- |
| Steam | Automatic | Official Steam Web API (owned games and wishlist) |
| RetroManager | Automatic | Read-only, from RetroManager's `/api/shelf` route (or a saved copy of it) |
| IGDB metadata | Automatic, off by default | Covers, descriptions, years, developers, DLC lists |
| Nintendo Switch | Manual entries | Nintendo has no API |
| Epic, GOG, PlayStation, Xbox | Manual entries for now | Importers planned |
| Ubisoft Connect, EA app | Manual entries for now | CSV import planned |

Subscription libraries (Game Pass, PS Plus and similar) are never imported.
Only games you bought.

## Keeping personal data out of this repository

This repository must never contain personal details: no names, emails,
account or Steam IDs, API keys, tokens, library exports, hostnames or IP
addresses.

- Secrets and addresses live only in `.env` on the server (gitignored). The app
  reads them from the environment and never stores them in the database or
  shows them in a page.
- The library database lives in a Docker volume on the server, never in git.
- Test fixtures and the demo seed use made-up games only.
- `scripts/check_personal_data.py` refuses Steam account numbers, IP addresses,
  emails and key-shaped strings. Put your own words (names, server hostnames,
  usernames) in a local `.personal-denylist` file, one per line. It is
  gitignored, so the words themselves are never committed.
- CI runs that check and [gitleaks](https://github.com/gitleaks/gitleaks) over
  the full history on every push and pull request.
- Install the same checks locally before committing:

  ```sh
  pip install pre-commit
  pre-commit install
  ```

- On GitHub, turn on **Secret scanning** and **Push protection** under
  Settings → Code security for this repository.

## Deploying on the home server

You need Docker with the Compose plugin on the server.

1. Get the code onto the server:

   ```sh
   git clone https://github.com/DeltaGemini/GameManager.git
   cd GameManager
   ```

2. Create the env file from the template and lock it down:

   ```sh
   cp .env.example .env
   chmod 600 .env
   ```

3. Edit `.env`:
   - `GM_BIND_ADDRESS`: the server's address on your home network. Leave it as
     `127.0.0.1` for a first test on the server itself.
   - `STEAM_API_KEY` and `STEAM_ACCOUNT_ID` (see "Steam" below).
   - `RETROMANAGER_URL` (and `RETROMANAGER_PROFILE` if its login is on), or
     `RETROMANAGER_EXPORT_FILE` (see "RetroManager" below).
   - Optionally `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` for covers.

4. Build and start:

   ```sh
   docker compose up -d --build
   docker compose logs -f gamemanager
   ```

5. Open `http://<server-address>:8080` from a device on your home network, go
   to **Sync** and press **Sync all now**.

To update later: `git pull && docker compose up -d --build`. The library is
kept in the `gamemanager-data` volume across rebuilds. After changing `.env`,
run `docker compose up -d` so the container picks up the new values.

### Home network only

GameManager has no login, so it must not be reachable from the internet.
Three layers keep it on the home network:

1. **Port binding**: Compose publishes the port only on `GM_BIND_ADDRESS`, the
   server's home-network address (default `127.0.0.1`). Never use `0.0.0.0`
   on a server that has a public address.
2. **Address allowlist**: the app refuses any client outside
   `GM_ALLOWED_NETWORKS`, which defaults to the private home-network ranges
   (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, loopback and their IPv6
   equivalents). Narrow it to your own subnet if you like.
3. **No port forwarding**: do not forward the port on your router, and do not
   put GameManager behind a public reverse proxy or tunnel.

Form posts must also come from a GameManager page, so other websites cannot
change settings through your browser.

### Backups

The whole library is one SQLite file in the `gamemanager-data` volume:

```sh
docker compose exec gamemanager python -c \
  "import sqlite3; s=sqlite3.connect('/data/gamemanager.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d)"
docker compose cp gamemanager:/data/backup.db ./gamemanager-backup.db
```

Keep backups on the server or your own storage, never in this repository.

## Setting up integrations

### Steam

1. Create a Web API key at <https://steamcommunity.com/dev/apikey>.
2. Find your 17-digit Steam account number (shown on your profile URL or by
   any SteamID lookup).
3. In Steam, Profile → Privacy Settings, set **Game details** so the API can
   read it: set it to Public.
4. Put both in `.env` as `STEAM_API_KEY` and `STEAM_ACCOUNT_ID`.

Owned games and the wishlist are imported. The public Web API does not list
which DLC you own, so owned Steam DLC is not shown yet; DLC lists from IGDB
still appear as "not owned". Wishlisted DLC is shown under its base game.

### RetroManager

GameManager reads RetroManager's library over its HTTP API, read only. It
calls one route, `GET /api/shelf`, which RetroManager already serves for its
Bookcase page: every system with its games in one cached response. Nothing in
RetroManager needs changing.

- `RETROMANAGER_URL`: RetroManager's address on the home network (it serves on
  port 5000 by default).
- RetroManager has no API tokens. If its profile login is switched on, set
  `RETROMANAGER_PROFILE` to a profile to read as. A player profile is enough
  and needs no PIN; an admin profile also needs `RETROMANAGER_PIN`. GameManager
  signs in with `POST /api/accounts/login` and sends the session cookie it gets.
- Each game is identified by its system folder and ROM path, as in RetroManager
  (for example `snes/Some Game.sfc`). Entries whose ROM file is missing are
  skipped. The platform shown is RetroManager's full system name.
- "Open in RetroManager" opens RetroManager's Library page with that game
  selected: `<address>/?system=<system>&game=./<rom path>`, the same link
  RetroManager's own pages use.
- If GameManager should not call RetroManager directly, save the list instead
  (`curl <address>/api/shelf > retromanager-shelf.json`), mount it read only (see
  `docker-compose.yml`) and set `RETROMANAGER_EXPORT_FILE=/import/retromanager.json`.
  Keep `RETROMANAGER_URL` set as well if you want the links.

### IGDB metadata

1. Register an application at <https://dev.twitch.tv/console/apps> (category
   "Application Integration", OAuth redirect `http://localhost`).
2. Put the client ID and a new client secret in `.env` as `IGDB_CLIENT_ID` and
   `IGDB_CLIENT_SECRET`.
3. In GameManager, Settings → General, switch on **Fetch covers and details
   from IGDB**. Details are fetched after each sync, 50 games at a time.

Covers load from IGDB's image server in your browser.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt -e .
pytest
ruff check . && ruff format --check .
python scripts/check_personal_data.py
```

Try the UI with made-up games:

```sh
python scripts/seed_demo.py /tmp/gm-demo.db
GM_DB_PATH=/tmp/gm-demo.db GM_SCHEDULER=off GM_LISTEN_HOST=127.0.0.1 python -m gamemanager
```

### Adding an importer

1. Subclass `Importer` in `gamemanager/importers/` (see `steam.py`). Declare
   its `credentials` (env variable names only) and implement `fetch()`, which
   returns `ImportedItem`s. Raise `ImporterError(..., auth=True)` for rejected
   credentials, and never put a secret in an error message.
2. Register it in `IMPORTERS` in `gamemanager/importers/__init__.py` and remove
   its entry from `PLANNED`.
3. Add placeholder variables to `.env.example` and tests with made-up data.

Matching, merging, wishlist handling and removals are shared, so an importer
only needs to report what the source has right now.

## Project layout

```
gamemanager/
  web.py            routes and page data
  library.py        queries, import rules, duplicates, merging
  sync.py           runs importers, records status, background schedule
  importers/        Steam, RetroManager, and the planned list
  metadata/igdb.py  IGDB covers and details
  netguard.py       home-network guard and security headers
  templates/, static/
scripts/            personal-data check, demo seed
tests/              made-up fixtures only
```
