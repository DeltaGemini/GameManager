# Art, details, IGDB and ProtonDB

Back to the [README](../README.md).

## Art and details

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

## IGDB metadata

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

## Linux ratings (ProtonDB)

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
