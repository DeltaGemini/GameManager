# GameManager

A self-hosted, browse-only library of every game you own, across PC stores,
consoles and [RetroManager](https://github.com/DeltaGemini/RetroManager). It
runs in Docker on a home server, so the library is there even when the gaming
PC is off.

GameManager never launches games. It shows what you own and where, links out
to each store page and to the matching RetroManager entry, and answers
"Do I own this?" while you shop.

![The Library: sources on the left, games in the middle](docs/screenshots/library.png)

*Screenshots show made-up demo games only.*

## Highlights

- **One library** from Steam, Epic, GOG, PlayStation, Xbox, Nintendo, Ubisoft,
  EA, uploaded lists, games added by hand and RetroManager. Wishlists and DLC
  included; subscription libraries are not.
- **Do I own it?** ignores edition names and shows prices at many stores, with
  the lowest price ever seen.
- **Duplicates** across stores are offered for merging, and merges survive
  later syncs (with undo).
- **Collections, playing status, Pick for me, Stats and time played.**
- **Covers, banners and details** from the stores, RetroManager, IGDB and
  SteamGridDB, kept on your server. ProtonDB ratings for Linux.
- **Alerts through ntfy**: sync failures, expired logins, price drops, and
  daily or weekly digests.
- **Settings page for everything**: keys are typed in the browser, never
  shown again and never in git. Encrypted backup and restore.
- **Sync health** page, 12 themes shared with RetroManager, TV mode and a phone
  layout.
- **Home network only**: bound to a private address and refuses other clients.

| Game page | Settings |
| --- | --- |
| ![A game](docs/screenshots/game.png) | ![Settings](docs/screenshots/settings.png) |

| Sync health | Stats |
| --- | --- |
| ![Sync](docs/screenshots/sync.png) | ![Stats](docs/screenshots/stats.png) |

| Duplicates | Do I own it? |
| --- | --- |
| ![Duplicates](docs/screenshots/duplicates.png) | ![Check](docs/screenshots/check.png) |

<img src="docs/screenshots/library-phone.png" alt="Phone layout" width="240"> <img src="docs/screenshots/theme-switch.png" alt="Switch theme" width="520">

## Quick start

```sh
git clone https://github.com/DeltaGemini/GameManager.git
cd GameManager
cp .env.example .env && chmod 600 .env     # set GM_BIND_ADDRESS
docker compose up -d --build
```

Open `http://<server-address>:8080`, add your stores under **Settings**, then
press **Sync all now** on the Sync page. On openmediavault, or to use the
prebuilt image `ghcr.io/deltagemini/gamemanager`, see [Install](docs/install.md).

## Documentation

| Page | What is in it |
| --- | --- |
| [Features](docs/features.md) | Everything the app does, and the list of supported stores |
| [Install and update](docs/install.md) | Docker, openmediavault, keeping it on the home network |
| [Store integrations](docs/integrations.md) | Steam, Epic, GOG, PlayStation, Xbox, Nintendo, Ubisoft, EA, Switch lists |
| [RetroManager](docs/retromanager.md) | Connecting your retro library |
| [Art, IGDB and ProtonDB](docs/art-metadata.md) | Pictures, details and Linux ratings |
| [Notifications](docs/notifications.md) | ntfy setup, digests, price alerts |
| [Backups](docs/backups.md) | Backup, encrypted keys, restore |
| [Privacy and security](docs/security.md) | Where secrets live, what CI checks |
| [Development](docs/development.md) | Running locally, adding an importer, layout, credits |

Epic, GOG, PlayStation, Xbox and Nintendo have no public library API, so those
importers are **unofficial** and may break; see [Features](docs/features.md).

## Versions

Releases and notes are on the [Releases page](https://github.com/DeltaGemini/GameManager/releases).
