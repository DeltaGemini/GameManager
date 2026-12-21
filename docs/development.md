# Development

Back to the [README](../README.md).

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

## Adding an importer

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
docs/               user documentation, screenshots, design notes
tests/              made-up fixtures only
```

The page styles follow RetroManager's front end and use its class names
(`rm-header`, `sidebar`, `system-item`, `game-item`, `btn-primary`, `gd-...`)
and colour tokens (`--bg-primary`, `--accent-pink` ...), so a theme rule from
RetroManager's `header.css` carries over as it is. `static/theme.js` holds the
theme list, `static/themes.css` the palettes and `static/app.css` the layout.

## Credits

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
