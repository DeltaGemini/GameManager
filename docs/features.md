# Features

Everything GameManager does, and which stores it can read. Back to the [README](../README.md).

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
  when a wishlist game drops below your price. See [Notifications](notifications.md).
  On a phone, Settings shows its list of sections first (Appearance, General,
  each integration) and then just the one you pick, with "All settings" to go
  back.
- **Store icons**: each store's own icon (Steam, GOG, Epic, Ubisoft, EA,
  PlayStation, Xbox, Nintendo Switch, RetroManager) on the Library's sources,
  the badges, Settings, Sync, store links and price rows. They take their
  colour from the theme and are drawn as vectors, so they stay sharp on a
  phone or a TV. A source or shop with no icon gets a game pad or a shop.
- **Themes**: the same fifteen colour themes as RetroManager (Midnight,
  Daylight, Black, Slate, Terminal, Sepia, Switch, Switch Light, Starship
  Panels, Starship Panels · Blue, Starship Bridge · 1960s, Vaporwave, and three Evangelion themes after
  EVA-UI: Original, Modern, Mono; see [third-party.md](third-party.md)), from the 🎨 Theme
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
marks as in Game Pass (see [Xbox](integrations.md#xbox-unofficial)).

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
