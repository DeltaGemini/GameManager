# Backups

Back to the [README](../README.md).

## Backups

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
