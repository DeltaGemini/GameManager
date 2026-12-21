# RetroManager

How GameManager reads RetroManager.

## RetroManager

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
