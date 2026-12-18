# GameManager

A self-hosted, browse-only library of every game you own, across PC stores,
consoles and RetroManager. It runs in Docker on a home server, so the library
is there even when the gaming PC is off.

GameManager never launches games. It shows what you own and where, links out
to each store page and to the matching RetroManager entry, and answers
"Do I own this?" while you shop.

## What it does (phase 1)

- **Library**: laid out like RetroManager's. Sources down the left (each
  with its counts), the games in the middle as a list or a cover grid, and the
  chosen game on the right. Filters for owned or wishlist, PC stores, consoles
  or retro, and individual sources. Press `/` to search and `Esc` to close
  the chosen game. On a phone it shows one column at a time; on a TV
  everything is drawn larger.
- **A game** (`/game/<id>`, or chosen in the Library): store links out,
  release year, developer, description, DLC and expansions (owned or not),
  and which store entries were merged into it.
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
- **Themes**: the same eleven colour themes as RetroManager (Midnight,
  Daylight, Black, Slate, Terminal, Sepia, Switch, Switch Light, Starship
  Panels, Starship Panels · Blue, Starship Bridge · 1960s), from the 🎨 Theme
  menu in the header or Settings > Appearance. The choice is remembered in each
  browser, so a TV and a phone can each have their own.

| Integration | Phase 1 | How |
| --- | --- | --- |
| Steam | Automatic | Official Steam Web API (owned games and wishlist) |
| RetroManager | Automatic | RetroManager's own API, read only (or a JSON export file) |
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
   - `RETROMANAGER_URL`, plus `RETROMANAGER_PROFILE` if RetroManager's login
     is on (see "RetroManager" below).
   - Optionally `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` for covers.

4. Build and start (or set `image: ghcr.io/deltagemini/gamemanager:latest`
   instead of `build: .` in `docker-compose.yml` to use GitHub's build):

   ```sh
   docker compose up -d --build
   docker compose logs -f gamemanager
   ```

5. Open `http://<server-address>:8080` from a device on your home network, go
   to **Sync** and press **Sync all now**.

To update later: `git pull && docker compose up -d --build`. The library is
kept in the `gamemanager-data` volume across rebuilds. After changing `.env`,
run `docker compose up -d` so the container picks up the new values.

### On openmediavault (Compose plugin)

GitHub builds the image on every change to `main` and publishes it as
`ghcr.io/deltagemini/gamemanager` (for both x86-64 and ARM64 servers). The
server only pulls it: no git, no build tools and no clone needed.

`deploy/omv/gamemanager.yml` is ready for the openmediavault Compose plugin.

1. Services > Compose > Files > **Add**. Name it `gamemanager`.
2. Paste `deploy/omv/gamemanager.yml` into the **Compose** box.
3. Paste `deploy/omv/gamemanager.env.example` into the **Environment** box and
   fill in the values. `GM_BIND_ADDRESS` (the server's home-network address,
   from Network > Interfaces) is required.
4. Save, select the file and press **Up**.
5. Open `http://<server-address>:<GM_PORT>` from a device on your home network.

Pressing **Up** again later pulls the newest image, which is how you update.
The library lives in the `gamemanager-data` Docker volume, so it survives
updates; back it up as shown under "Backups".

The image package must be public for the server to pull it without a login
(a one-time setting on GitHub: the package page > Package settings > Danger
Zone > Change visibility > Public).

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
2. For `STEAM_ACCOUNT_ID`, use your 17-digit Steam account number, your
   profile address, or your custom profile name. GameManager works out the
   number from any of these.
3. In Steam, Profile → Privacy Settings, set **Game details** so the API can
   read it: set it to Public.
4. Put both in `.env` as `STEAM_API_KEY` and `STEAM_ACCOUNT_ID`.

Owned games and the wishlist are imported. The public Web API does not list
which DLC you own, so owned Steam DLC is not shown yet; DLC lists from IGDB
still appear as "not owned". Wishlisted DLC is shown under its base game.

### RetroManager

GameManager reads RetroManager's own API, read only: `GET /api/systems`, then
`GET /api/systems/<system>/games` for each system with games. Only entries
whose ROM file exists are imported, with their system name, release year,
developer, genre and description. Each game links back to its page in
RetroManager (`<address>/?system=<system>&game=<rom path>`).

- Set `RETROMANAGER_URL` to RetroManager's address as the GameManager
  container can reach it, for example `http://<server-address>:5000`.
- If RetroManager's login is on, set `RETROMANAGER_PROFILE` to a **player**
  profile. Players sign in without a PIN, and a player can only read the
  library. Admin profiles need a PIN and are refused on purpose.
- Instead of the address you can mount a JSON export and set
  `RETROMANAGER_EXPORT_FILE=/import/retromanager.json` (uncomment the volume
  line in `docker-compose.yml`). The file holds a list of games, each with
  `system`, `path` and `name`.

If both apps run on the same server, `localhost` inside the GameManager
container means the container itself, so use the server's address. Give only
the address and port: anything after it (such as `/shelf`) is ignored.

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

The page styles follow RetroManager's front end and use its class names
(`rm-header`, `sidebar`, `system-item`, `game-item`, `btn-primary`, `gd-...`)
and colour tokens (`--bg-primary`, `--accent-pink` ...), so a theme rule from
RetroManager's `header.css` carries over as it is. `static/theme.js` holds the
theme list, `static/themes.css` the palettes and `static/app.css` the layout.

### Credits

| What | Where | Author | Licence |
| --- | --- | --- | --- |
| Oxygen font (Switch themes) | `gamemanager/static/themes/switch/Oxygen-Regular.ttf` | Vernon Adams | SIL Open Font License 1.1 (`OFL.txt` beside it) |
| Antonio font (Starship Panels themes) | `gamemanager/static/themes/starship/Antonio.ttf` | The Antonio Project Authors | SIL Open Font License 1.1 (`Antonio-OFL.txt`) |
| Michroma font (Starship Bridge theme) | `gamemanager/static/themes/starship/Michroma-Regular.ttf` | The Michroma Project Authors | SIL Open Font License 1.1 (`Michroma-OFL.txt`) |
| Night-sky background (Switch theme) | `gamemanager/static/themes/switch/background.svg` | Drawn for RetroManager by its `tools/make_background.py` | Same as RetroManager |
