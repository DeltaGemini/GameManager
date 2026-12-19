# Vendored icons

The store icons GameManager shows (sidebar sources, Settings, Sync, badges, store
links and price rows). They are copied here unchanged and built into one sprite,
`gamemanager/static/icons/stores.svg`, by `python scripts/make_store_icons.py`.
Nothing is fetched from the internet when the app runs.

| Folder | Library | Version | Licence |
| --- | --- | --- | --- |
| `simple-icons/` | [Simple Icons](https://simpleicons.org) (npm `simple-icons`) | 16.41.0 | CC0 1.0 (`simple-icons/LICENSE.md`); read `simple-icons/DISCLAIMER.md` |
| `bootstrap-icons/` | [Bootstrap Icons](https://icons.getbootstrap.com) (npm `bootstrap-icons`) | 1.13.2 | MIT (`bootstrap-icons/LICENSE`) |
| `gamemanager/` | RetroManager's cartridge icon redrawn in one colour | | MIT, same as this repository |

Simple Icons has no Xbox or Nintendo icons (both brands asked for theirs to be
removed), so those come from Bootstrap Icons, along with the generic icons
(game pad for a source with no icon, shop for a shop with no icon, and the
Settings section icons).

Brand names and logos belong to their owners. GameManager shows them only to say
which store a game is from; it is not affiliated with or endorsed by any of them.

To add an icon: copy its SVG into the right folder, add it to `ICONS` in
`scripts/make_store_icons.py` and to `SYMBOLS` in `gamemanager/icons.py`, run the
script, and commit the new sprite.
