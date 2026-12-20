# GameManager

A self-hosted, browse-only library of every game you own, across PC stores,
consoles and RetroManager. It runs in Docker on a home server, so the library
is there even when the gaming PC is off.

GameManager never launches games. It shows what you own and where, links out
to each store page and to the matching RetroManager entry, and answers
"Do I own this?" while you shop.

## What it does

- **Library**: laid out like RetroManager's. Sources down the left (each
  with its counts), the games in the middle as a list or a cover grid, and the
  chosen game on the right (until a game is chosen, the games use that room).
  Filters for owned or wishlist, PC stores, consoles or retro, and individual
  sources. Press `/` to search, `Esc` to close the chosen game, and the arrow
  keys to move between games or sources. On a phone it shows one column at a
  time. **TV mode** (Settings > Appearance > Screen size, and on by itself in
  a smart TV's or streaming stick's own browser) draws everything about 1.7
  times larger with more room around it, for reading from the sofa with a
  remote.
- **A game** (`/game/<id>`, or chosen in the Library): store links out,
  release year, developer, description, DLC and expansions (owned or not),
  and which store entries were merged into it.
- **Do I own it?**: a quick search that ignores edition names
  ("Definitive Edition", "Gold") and suggests close matches.
- **Prices**: search "Do I own it?" for a game you don't own and it shows
  what it costs at Steam, GOG, the Nintendo eShop and the Xbox Store (in your
  country's currency), plus Epic, Humble, Fanatical and others through
  CheapShark (US dollars, no key) or IsThereAnyDeal (your currency, free key),
  with the lowest price ever seen and a link to each store page. It also says
  if the game is already on one of your wishlists. Wishlist games get the same
  prices on their game page and their cheapest price in the Library ("Check
  wishlist prices" checks them all in the background). Prices are only looked
  up when asked for and are kept on the server for 12 hours (Settings > Prices:
  country, how long to keep them, which stores, the IsThereAnyDeal key).
  PlayStation and the Epic store have no public price address, so they get a
  link to their own search instead.
- **Duplicates**: the same game bought on two stores, or sold under an edition
  name, is offered for merging. Merges survive later syncs.
- **Sync**: each integration's status, last sync and a "Sync now" button, plus
  a form to add games by hand (Switch, discs, anything without an importer).
- **Settings**: every integration in one place, set up from the page itself:
  type in the Steam key and account, RetroManager's address and profile, or
  the IGDB client ID and secret, then **Save and test**. Values are shown only
  as SET (saved here, or from the env file), MISSING or EXPIRED OR REJECTED,
  never their values. Per-integration switches for enabled, wishlist and DLC;
  general switches for showing DLC, IGDB metadata and the auto-sync schedule
  (every night at a time you choose, by default 03:00, or every 1 or 6 hours).
- **Collections and playing status**: your own lists ("Co-op", "Play next"),
  made and ticked on a game's page and managed in Settings › Collections, plus
  a Backlog / Playing / Played / Dropped status per game. Both filter the
  Library (sidebar), are kept when duplicates are merged, and go into backups.
- **Pick for me** (Library toolbar): "What should I play?" picks one game you
  own at random, narrowed by store, system, genre, playing status (finished and
  dropped games are left out unless asked) and collection.
- **Stats** (link in the Library's top bar): games owned, the share owned on
  more than one store and the extra copies, and counts by store, system,
  release decade and year, playing status and collection; each chart is also a
  plain table for screen readers.
- **Time played** from Steam (owned games list), PlayStation (the
  PlayStation app's game list, PS4 and PS5 versions added together) and
  Nintendo (the Nintendo Account's play history): shown on
  each game, in the list, sorted by **Most played**, filtered by **Never
  played**, and totalled on Stats. Other stores don't share it.
- **Notifications** through [ntfy](https://ntfy.sh): an alert when a sync fails,
  a store login expires or a key is rejected (and when it works again), and
  when a wishlist game drops below your price. See below.
  On a phone, Settings shows its list of sections first (Appearance, General,
  each integration) and then just the one you pick, with "All settings" to go
  back.
- **Store icons**: each store's own icon (Steam, GOG, Epic, Ubisoft, EA,
  PlayStation, Xbox, Nintendo Switch, RetroManager) on the Library's sources,
  the badges, Settings, Sync, store links and price rows. They take their
  colour from the theme and are drawn as vectors, so they stay sharp on a
  phone or a TV. A source or shop with no icon gets a game pad or a shop.
- **Themes**: the same twelve colour themes as RetroManager (Midnight,
  Daylight, Black, Slate, Terminal, Sepia, Switch, Switch Light, Starship
  Panels, Starship Panels · Blue, Starship Bridge · 1960s, Vaporwave), from the 🎨 Theme
  menu in the header or Settings > Appearance. The choice is remembered in each
  browser, so a TV and a phone can each have their own.

| Integration | Status | How |
| --- | --- | --- |
| Steam | Automatic | Official Steam Web API (owned games and wishlist) |
| Epic Games | Automatic, **unofficial** | One-time sign-in from Settings; Epic's launcher services (owned games, DLC, wishlist) |
| GOG | Automatic, **unofficial** | One-time sign-in from Settings; GOG Galaxy's services (owned games, DLC, wishlist) |
| Ubisoft Connect, EA app | Uploaded list | CSV or JSON file uploaded in Settings (no public APIs) |
| Nintendo Account | Automatic, **unofficial** | One-time sign-in from Settings (paste a link); Switch and Switch 2 digital games (Virtual Game Cards) plus everything played, with time played |
| Nintendo Switch | Manual entries or uploaded list | For anything the Nintendo Account source can't see, such as cartridges never played |
| RetroManager | Automatic | RetroManager's own API, read only (or a JSON export file) |
| PlayStation | Automatic, **unofficial** | One-time sign-in from Settings (paste an NPSSO); PS4 and PS5 games and add-ons you bought, not PS Plus |
| Xbox | Automatic, **unofficial** | One-time Microsoft sign-in from Settings; your Xbox title history, Game Pass games left out by default |
| Store art and details | Automatic, on by default | Covers, banners, logos, screenshots and details from Steam, GOG, Epic, Nintendo and RetroManager, kept on the server; pick any game's pictures by hand |
| SteamGridDB art | Optional, off until a key is entered | Community covers, banners and logos for games nothing else has |
| IGDB metadata | Automatic, off by default | Fills what the stores don't have; release dates, genres, ratings, similar games, DLC lists |
| ProtonDB (Linux ratings) | Automatic, on by default, **unofficial** | How well each PC game runs on Linux through Proton, from ProtonDB's community reports |

Subscription libraries (Game Pass, PS Plus and similar) are not imported.
Only games you bought (free games you claimed on Epic or GOG count as yours).
Xbox is the one exception to be aware of: Microsoft offers no list of bought
games, so GameManager reads your Xbox title history and leaves out games Xbox
marks as in Game Pass (see [Xbox](#xbox-unofficial)).

**What is unofficial and may break.** Epic, GOG, Sony and Microsoft publish
no library API for other apps. GameManager uses the same sign-in and library
calls as the open-source launchers legendary, Heroic and lgogdownloader and the
open-source psn-api and Xbox Live libraries, with the stores' own public app
client IDs. The stores can change these at any time. When
that happens, that store's sync stops with a plain message on the Sync page
(and the header shows "needs attention"), its games stay in the library, and
the other integrations carry on. The wishlist calls are the most fragile part:
if one fails, owned games still import and the message says "Wishlist
skipped".

## Keeping personal data out of this repository

This repository must never contain personal details: no names, emails,
account or Steam IDs, API keys, tokens, library exports, hostnames or IP
addresses.

- Keys and addresses typed into Settings are kept in one owner-only file in
  the data volume (`/data/settings/connectors.json`), never in the library
  database, never shown in a page (only SET, MISSING or REJECTED) and never in
  git. Values in `.env` on the server (gitignored) still work: a value saved in
  Settings wins, and clearing it there falls back to `.env`.
- Store logins (Epic, GOG, PlayStation, Xbox, Nintendo) are kept as owner-only files in the data volume
  (`/data/tokens/`), never in the library database, never shown in a page,
  never written to the logs (the HTTP client's request log is switched off
  because some sign-in calls carry a code in the address).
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
- The `docker` CI check scans the built image with
  [Trivy](https://github.com/aquasecurity/trivy) and fails on critical or high
  findings that have a fix available. The image ships without pip, and the
  published image is rebuilt every Monday so Debian security fixes reach
  `:latest` on their own.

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
   - The integration values below are optional here: you can type them into
     GameManager's Settings page instead once it is running.
   - `STEAM_API_KEY` and `STEAM_ACCOUNT_ID` (see "Steam" below).
   - `RETROMANAGER_URL`, plus `RETROMANAGER_PROFILE` (and `RETROMANAGER_PIN`
     for a profile with a PIN) if RetroManager's login is on (see
     "RetroManager" below).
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

**Settings › Backup** downloads one `.zip` with everything GameManager knows:
the library database (games, store entries, wishlists, games added by hand,
duplicate decisions, pictures picked by hand, kept prices, every setting) and
uploaded game lists. Two things are optional:

- **Keys and logins** (values saved in Settings and the store logins in
  `/data/tokens/`) go in only when you type a passphrase (10 characters or
  more). They are encrypted with AES-256-GCM, with the key made from the
  passphrase by scrypt; GameManager doesn't keep the passphrase. Without one,
  nothing secret is written to the file.
- **Pictures** (`/data/media/`) go in only when ticked. Left out, they are
  fetched again by themselves after a restore.

Values in the server's env file (or the openmediavault Environment box) are
never included; keep that file yourself.

**Restore** on the same page replaces the library and settings with the
backup's. The file is checked first (its contents, the database's integrity
and the passphrase); if anything is wrong nothing changes. Before replacing
anything, a copy of the current database is written to
`/data/backups/before-restore-<time>.db` (the newest three are kept). A
restore is refused while a sync or picture run is going on.

The whole `gamemanager-data` volume is the other way to back up; it holds the
logins unencrypted, so keep such a copy private.

Keep backups on the server or your own storage, never in this repository.

## Setting up integrations

### Steam

1. Create a Web API key at <https://steamcommunity.com/dev/apikey>.
2. For `STEAM_ACCOUNT_ID`, use your 17-digit Steam account number, your
   profile address, or your custom profile name. GameManager works out the
   number from any of these.
3. In Steam, Profile → Privacy Settings, set **Game details** so the API can
   read it: set it to Public.
4. In GameManager, open **Settings → Steam**, type both in and press **Save and
   test**. (Or put them in `.env` as `STEAM_API_KEY` and `STEAM_ACCOUNT_ID`.)

Owned games and the wishlist are imported. The public Web API does not list
which DLC you own. DLC lists from IGDB still appear on the game page, marked
**not known** for games you own only on stores that can't say (Steam, Xbox,
Nintendo); press **I own it** on the ones you have and GameManager remembers.
Wishlisted DLC is shown under its base game.

### Epic Games (unofficial)

No env values needed. In GameManager, open **Settings → Epic Games**:

1. Press **Open Epic sign-in**. Epic's own page opens in a new tab (a phone
   works fine).
2. Sign in. Epic then shows a short page of text containing
   `"authorizationCode":"…"`.
3. Copy the code (or the whole page), paste it into the box in Settings and
   press **Connect** within a few minutes. The first sync starts by itself.

Owned games and DLC come from Epic's library, names from Epic's public
catalogue (cached in the data volume so later syncs are quick), and the
wishlist from Epic's store. Unreal Engine marketplace items and mods are left
out. Store links go to the game's Epic page, or to an Epic store search when
Epic doesn't say which page it is.

The login refreshes itself on every sync, so with auto-sync on it keeps
working. If auto-sync is off for several weeks, or you change your Epic
password, Settings shows **EXPIRED OR REJECTED**: repeat the three steps.
**Disconnect** deletes the login from the server (tick the box to also remove
the imported games). If Epic ever changes its launcher client, set
`EPIC_CLIENT_ID` and `EPIC_CLIENT_SECRET` in the env file to the new public
values.

### GOG (unofficial)

No env values needed. In GameManager, open **Settings → GOG**:

1. Press **Open GOG sign-in** and sign in to GOG in the new tab.
2. The tab lands on a mostly blank page whose address starts with
   `embed.gog.com/on_login_success` and contains `code=`.
3. Copy that whole address, paste it into Settings and press **Connect**
   within a few minutes.

Owned games and DLC come from your GOG account, names and store pages from
GOG's public catalogue, and the wishlist from your GOG account. Bundles
(packs) are left out, since the games in them are listed on their own. DLC is
shown under its base game. `GOG_CLIENT_ID` and `GOG_CLIENT_SECRET` can
override GOG Galaxy's public client if GOG changes it.

### PlayStation (unofficial)

No env values needed. In GameManager, open **Settings → PlayStation**:

1. Press **Open playstation.com** and sign in to your PlayStation account.
2. In the same browser, open `https://ca.account.sony.com/api/v1/ssocookie`.
   It shows one line, `{"npsso":"…"}`, with 64 letters and digits.
3. Copy that line (or just the 64 characters), paste it into Settings and
   press **Connect**.

Treat the NPSSO like a password. The server swaps it for a PlayStation login
straight away and does not keep it. The login lasts about two months and is
renewed on each sync; if it lapses, Settings says so and you paste a new NPSSO.

Games come from the "Purchased" list of the PlayStation website (PS4 and
PS5). Games you got through PS Plus are left out, and the PS4 and PS5
versions of one game are shown as one. Bought add-ons (DLC) come from the
PlayStation app's list of things you own (as the open-source psnawp reads it)
and are shown under their game; add-ons from PS Plus, in-game currency and
anything inactive are left out. If that list can't be read, games still import
and the sync says add-ons were skipped. PS3 and Vita purchases and the
PlayStation Store wishlist are not available: add those by hand if you want
them. Store links go to the game's PlayStation Store page. PlayStation's own
picture is a square icon, so IGDB's box art is preferred when IGDB is on.

### Xbox (unofficial)

No env values needed. In GameManager, open **Settings → Xbox**:

1. Press **Open Microsoft sign-in** and sign in with the Microsoft account you
   use on Xbox.
2. The tab lands on a blank page whose address starts with
   `login.live.com/oauth20_desktop.srf` and contains `code=`.
3. Copy that whole address, paste it into Settings and press **Connect**
   within a few minutes.

Microsoft has no API that lists the games an account bought, so GameManager
reads your **Xbox title history** (the Xbox app's "My games"): games played or
installed on Xbox or Windows with that account. That means:

- a game you bought but never started may be missing (add it by hand);
- games Xbox marks as in Game Pass are left out, including ones you also
  bought. Switch on **Include Game Pass games** under "What to import" to keep
  them;
- apps and phone-only titles are left out. Add-ons and the Xbox wishlist are
  not available.

Names, box art, banners, logos, screenshots, descriptions, developers and
release years come from Xbox along with the list. Store links go to the
game's Microsoft Store page. GameManager signs in with the Xbox app's public
client. After signing in, the browser lands on a blank
`login.live.com/oauth20_desktop.srf#access_token=...` page: paste that whole
(long) address into Settings. If the sign-in fails, Settings shows
Microsoft's own reason, and the container log has it too. `XBOX_CLIENT_ID` in the env file swaps in your own Microsoft (Entra)
app's client ID instead (redirect address
`https://login.live.com/oauth20_desktop.srf`, personal Microsoft accounts;
not yet tried with a real app).

### Nintendo Account (unofficial)

No env values needed. In GameManager, open **Settings → Nintendo Account**:

1. Press **Open Nintendo sign-in** and sign in to your Nintendo Account (a PC
   browser is easiest).
2. A page with a red **Select this account** button appears. Don't press it:
   right-click it (long-press on a phone) and choose **Copy link address**.
   The link starts with `npf`, a string of letters and `://auth#`.
3. Paste it into Settings and press **Connect** within a few minutes. The link
   works once.

The server swaps the link's one-time code for a Nintendo session that lasts
about two years and keeps it in the data volume. GameManager signs in as
Nintendo's own Store app, the same way Playnite's Nintendo add-on and other
open-source tools do. Nintendo's terms don't allow that; no bans have been
reported, but use it at your own risk. When the session lapses, sync stops
with a "sign in again" message (and an ntfy alert, if set up).

Each sync reads two lists and joins them:

- **Virtual Game Cards** (the Nintendo Account portal's list): every game
  with a digital licence, played or not, Switch and Switch 2. It needs the
  account's country, which comes with the sign-in. Cards that only hold
  add-ons (DLC for a game on a cartridge) are skipped. If Nintendo changes
  this list and sync keeps failing, switch off **Digital library** under
  "What to import" to carry on with the play history alone.
- **Play history** (the Nintendo Store app's): every game launched on the
  account, cartridges included, with minutes played and the last time played.
  A game here with no Virtual Game Card was most likely played from a
  cartridge (free games show up the same way).

Nintendo Switch Online apps (NES, SNES and the other classics) come with the
subscription and are left out. There are no purchase dates, wishlist or add-on
list. Pictures and details come from Nintendo's European store search, as for
the Switch list. Cartridges you have never played aren't in either list: add
them by hand or with the Switch list below.

### Ubisoft Connect, EA app and Switch lists

Ubisoft, EA and Nintendo have no API to read a library from, so these take a
list. In **Settings → Ubisoft Connect** (or EA app, or Nintendo Switch),
upload a CSV or JSON file. Uploading again replaces the list: games missing
from the new file leave the library, and games you added by hand stay.

CSV columns, in any order, with a header row (only `title` is required; a
file of bare titles with no header also works):

| Column | Values |
| --- | --- |
| `title` | The game's name |
| `status` | `owned` (default) or `wishlist` |
| `type` | `game` (default) or `dlc` |
| `base_game` | For DLC: the base game's title (from any store) |
| `store_url` | The game's store page, `https://` only (optional) |
| `platform` | Such as `Cartridge` or `Digital` (optional) |

JSON is a list of objects with the same keys, or `{"games": [...]}`. Settings
has a template to download. Ubisoft games without a `store_url` link to a
Ubisoft Store search.

Switch games can also still be added one at a time with **Add a game by
hand** on the Sync page.

### RetroManager

GameManager reads RetroManager's own API, read only: `GET /api/systems`, then
`GET /api/systems/<system>/games` for each system with games. Only entries
whose ROM file exists are imported, with their system name, release year,
developer, genre and description. Each game links back to its page in
RetroManager (`<address>/?system=<system>&game=<rom path>`).

- In **Settings → RetroManager** (or `.env`), set the address (`RETROMANAGER_URL`) to RetroManager's address as the GameManager
  container can reach it, for example `http://<server-address>:5000`.
- If RetroManager's login is on, set **Player profile** (`RETROMANAGER_PROFILE`)
  to the profile's name exactly as RetroManager shows it. A player profile
  signs in without a PIN.
- If that profile asks for a PIN when you sign in to RetroManager (admin
  profiles do), also type the PIN into **Profile PIN** (`RETROMANAGER_PIN`),
  then press **Save and test**. Like the other credentials it is kept in the
  owner-only settings file, never shown again, and Settings only says whether
  it is set or was rejected. GameManager still only reads from RetroManager.
  If the PIN is wrong, Settings says so; after five wrong PINs RetroManager
  pauses sign-ins for that profile for a minute. A player profile is the
  safer choice when you have one.
- Instead of the address you can mount a JSON export and set
  `RETROMANAGER_EXPORT_FILE=/import/retromanager.json` (uncomment the volume
  line in `docker-compose.yml`). The file holds a list of games, each with
  `system`, `path` and `name`.

If both apps run on the same server, `localhost` inside the GameManager
container means the container itself, so use the server's address. Give only
the address and port: anything after it (such as `/shelf`) is ignored.

### Art and details

After each sync GameManager fetches pictures (cover, banner, logo, wide
header and up to 4 screenshots) and details (description, genre, developer,
release year) for every game. **Settings → Art and details** switches it, and
screenshots, on or off, shows the disk space used, and has **Fetch now**,
**Look at every game again** and **Remove all pictures**.

- **Restarts.** A run keeps going until no game is waiting (or a store starts
  limiting requests). Progress is saved game by game, so if the container is
  stopped or recreated part way (Compose Up with a new image), pictures
  already saved are kept and never fetched again, half-written files are
  removed, and the run carries on by itself about 15 seconds after
  GameManager starts. Settings → Art and details shows when a run was cut
  short.

- **Where from.** Each game's own store first, in the order Steam, GOG, Epic,
  Xbox, Nintendo (Switch games), then RetroManager's own pictures (retro
  games), then IGDB (when it's switched on), and SteamGridDB last (only with a
  key). A picture that won't download is taken from the next source. Details
  only fill fields that are still empty.
- **Nintendo.** Switch games (from the Nintendo Account, added by hand or from an uploaded list) are
  looked up by title in Nintendo's European store search: box art, a wide
  banner, a description, genres and the release year. Unofficial; no key. A
  title match must have the same numbers, so a sequel is never taken.
- **RetroManager.** Retro games use the pictures RetroManager already has,
  read through its `/api/media/` with the address and profile under
  Settings → RetroManager. These are the only pictures fetched from the home
  network, and only from that address. **No media folder needs mounting into
  GameManager**: RetroManager finds each game's files in its own media folder
  (matching ROM names, and its short system folder names such as `snes` to
  `Super Nintendo`) and hands GameManager the paths, so GameManager shows the
  same pictures RetroManager does, even when RetroManager is on another
  machine. Which picture goes where:

  | GameManager | RetroManager media, first one the game has |
  |---|---|
  | Cover | `box2d`, `box3d`, `posters`, then the gamelist image (usually the Mix) |
  | Banner behind the details | `fanart`, else `screenshot`, as RetroManager's game panel shows it |
  | Logo | `wheel`, `marquee` |
  | List picture (landscape) | `mix`, `images` |
  | Screenshots | `screenshot`, `screenshottitle` |

  A picture re-scraped or removed in RetroManager is picked up on the next
  full sync (**Sync all**, or the schedule). A game with no pictures in
  RetroManager falls through to IGDB and SteamGridDB, then to its title tile.
- **SteamGridDB (optional).** Off until you paste a free API key (steamgriddb.com,
  Preferences › API) into Settings → Art and details and press **Save and
  test**. It is asked only about games still missing a cover, banner or logo,
  by Steam app id where known, otherwise by title.
- **Pick by hand.** On a game's page, **Change pictures** shows every source's
  cover, banner, logo, list picture and screenshots side by side. **Use this**
  keeps that choice, even after **Remove all pictures**; **Show no …** hides a
  kind; **Back to automatic** lets GameManager choose again. If the pictures are
  of the wrong game, **Wrong game?** searches IGDB and SteamGridDB by another
  title so you can pick the right one.
- **No keys needed** for the stores: these are the addresses the stores' own
  pages and launchers use (Steam's store API and image server, GOG's public
  catalogue, and the Epic catalogue the Epic sign-in already reads). They are
  unofficial and could change; if one does, its games
  fall back to the next source and the pictures already kept stay.
- **Kept on the server.** Pictures are downloaded once, made smaller and
  saved as WebP under `/data/media/<game id>/` in the data volume, so pages
  load quickly and work when a store is down, and the stores never see what
  you browse. Expect roughly 0.7 MB a game with screenshots, 0.25 MB without.
- **Pace.** Steam's store allows about 200 look-ups in 5 minutes, so each run
  does up to 300 games and a big library is finished over a few runs.
- Downloads only go to internet addresses: an address that points at the home
  network (or redirects there) is refused.

### Notifications (ntfy)

GameManager sends alerts the same way the Ops hub does: a plain POST to your
ntfy server's topic. In **Settings › Notifications** enter the server address
(your own, or `https://ntfy.sh`), the topic, an access token if the server
needs one, and optionally GameManager's own address so tapping an alert opens
the right page; then press **Save and send test**. The values can also come from
the env file (`NTFY_URL`, `NTFY_TOPIC`, `NTFY_TOKEN`, `GM_URL`). Like other keys
they are kept in the owner-only settings file and never shown again; the topic
is treated as secret too.

Alerts are sent only when something changes, so an hourly schedule doesn't
repeat them: a login that needs signing in again (high priority), a sync that
starts failing, the same integration working again, and wishlist price drops.
A summary after every scheduled sync can be switched on too. Each kind has its
own switch.

**Digest**: under **How often**, choose **Daily digest** or **Weekly digest**
to get one message with everything since the last one, at the time (and, for
weekly, the day) you pick, in GameManager's time zone. Alerts wait on the
server until then; an empty digest is not sent, and if the ntfy server can't
be reached the alerts are kept for the next one. **Send login problems
straight away** (on by default) still sends an expired login or rejected key at
once. **Send waiting alerts now** sends what is held without waiting, and going
back to **Straight away** sends anything held.

**On your phone**: install the ntfy app (Android: Google Play or F-Droid;
iPhone: App Store), press **+** and type the same topic. For your own server,
tick **Use another server** and enter its address; if it needs a login, add
the user or token under the app's Settings › Manage users. Then press **Save
and send test** in GameManager.

**Price alerts**: on a wishlist game's page, fill in "Tell me when it costs
less than" (in the currency of Settings › Prices). After each scheduled sync the
prices of games with an alert are looked up, and when the cheapest store price
falls below yours you get an alert that opens the store page. It is sent once;
again only if the price drops further, or after it went back up and drops
again. Settings › Prices lists every alert.

### IGDB metadata

1. Register an application at <https://dev.twitch.tv/console/apps> (category
   "Application Integration", OAuth redirect `http://localhost`).
2. Type the client ID and a new client secret into **Settings → Metadata
   (IGDB)** and press **Save and test** (or put them in `.env` as
   `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET`).
3. In GameManager, Settings → General, switch on **Fetch covers and details
   from IGDB**. Details are fetched after each sync, 50 games at a time.

IGDB fills only what the stores left empty (it's the main source for Ubisoft,
EA and Switch list entries), and its cover, artwork and screenshots are
downloaded to the server like the stores' (see Art and details). A match must
have the same numbers in its title, so a sequel is never taken for the game.

### Linux ratings (ProtonDB)

PC games get a badge saying how well they run on Linux through Proton:
Platinum, Gold, Silver, Bronze or Borked, from
[ProtonDB](https://www.protondb.com)'s community reports. The game page adds
the number of reports, which way recent reports lean, and a link to the game on
ProtonDB, and the Library has a **Linux** filter (for example "Gold or better").

- Steam games are looked up by their Steam app. Games from other PC stores
  (GOG, Epic, Ubisoft, EA...) are matched to the Steam game with exactly the
  same title; a game with no such Steam game shows that it has no rating.
- Ratings are looked up after each sync, never while a page loads, and kept in
  the database. A game is asked about again after 7 days (3 to 30, chosen in
  **Settings → Linux**); games not on Steam are searched for again monthly.
- No key is needed. ProtonDB's summary address is public but unofficial.
  Switch it all off in **Settings → Linux**.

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

1. Subclass `Importer` in `gamemanager/importers/` (see `steam.py`), or
   `LoginImporter` for a store with a sign-in (see `epic.py`, `gog.py`), or
   `FileImporter` for an uploaded list (see `files.py`). Declare its
   `credentials` (env variable names only) and implement `fetch()`, which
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
  importers/        Steam, Epic, GOG, PlayStation, Xbox, Nintendo, uploaded lists, RetroManager
  vault.py          login tokens and uploaded lists in the data volume
  metadata/igdb.py  IGDB covers and details
  netguard.py       home-network guard and security headers
  templates/, static/
scripts/            personal-data check, demo seed
docs/               design notes (PlayStation and Xbox importers)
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
| Store icons (Steam, GOG, Epic, Ubisoft, EA, PlayStation, Humble, itch.io) | `gamemanager/static/icons/stores.svg`, from `vendor/icons/simple-icons/` | [Simple Icons](https://simpleicons.org) contributors | CC0 1.0 |
| Xbox, Nintendo Switch and general icons | `gamemanager/static/icons/stores.svg`, from `vendor/icons/bootstrap-icons/` | [Bootstrap Icons](https://icons.getbootstrap.com), The Bootstrap Authors | MIT (`vendor/icons/bootstrap-icons/LICENSE`) |

Store names and logos belong to their owners and are shown only to say which
store a game is from. The icons are vendored (no CDN) and built into one
sprite by `python scripts/make_store_icons.py`; see `vendor/icons/README.md`.
