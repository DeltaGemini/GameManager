# Privacy and security

Back to the [README](../README.md).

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

## Home network only

GameManager has no login. See [Home network only](install.md#home-network-only) for the three layers that keep it off the internet.
