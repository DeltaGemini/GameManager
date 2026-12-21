# Install and update

Run GameManager with Docker on a home server, or on openmediavault with the Compose plugin. Back to the [README](../README.md).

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
   - The integration values in [Store integrations](integrations.md) are optional here: you can type them into
     GameManager's Settings page instead once it is running.
   - `STEAM_API_KEY` and `STEAM_ACCOUNT_ID` (see [Steam](integrations.md#steam)).
   - `RETROMANAGER_URL`, plus `RETROMANAGER_PROFILE` (and `RETROMANAGER_PIN`
     for a profile with a PIN) if RetroManager's login is on (see
     [RetroManager](retromanager.md)).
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

## On openmediavault (Compose plugin)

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
updates; back it up as shown in [Backups](backups.md).

The image package must be public for the server to pull it without a login
(a one-time setting on GitHub: the package page > Package settings > Danger
Zone > Change visibility > Public).

## Home network only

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
