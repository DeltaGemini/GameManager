# GameManager: notes for Claude

Browse-only game library for a home server. FastAPI + Jinja templates + SQLite, Docker image on GHCR.
The repo is PUBLIC. Never commit names, emails, account or Steam IDs, keys, tokens, library exports,
hostnames or IPs. Fixtures are fictional. CI enforces this (scripts/check_personal_data.py + gitleaks).

## Map
- gamemanager/web.py: routes. templates/: pages (_detail.html, _macros.html are shared partials).
- importers/: one file per store (base.py, login.py = paste-code logins). New public client ids go in .gitleaks.toml.
- matching.py: duplicate merging. sync.py: import runs. metadata/, art/, prices/: IGDB, artwork, prices.
- vault.py / settings_store.py: secrets and settings live in /data, never in git.
- static/theme.js + static/themes.css: themes mirror RetroManager's (frontend/common/theme.js + header.css).
  Port RM theme changes here. tests/test_themes.py lists them.
- CSP blocks inline style attributes: use classes.

## Check your work
    pip install -r requirements-dev.txt
    ruff check . && ruff format --check .
    pytest -q                      # or pytest -q tests/test_<area>.py while iterating
    python scripts/check_personal_data.py
Demo data for screenshots: scripts/seed_demo.py.

## Screenshots
Only for visible UI changes. One desktop shot in the default theme, plus phone only if layout changed.
Don't shoot every theme or TV unless the change is theme- or TV-specific.

## Releases
- Bump version in pyproject.toml AND gamemanager/__init__.py, merge, then tag vX.Y.Z on main.
- Cloud sessions can't create tags/releases (403). Give the owner the tag name; GitHub generates the notes.
- Don't write release-notes files per change. The PR title/body is the record.
