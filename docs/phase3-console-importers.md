# Phase 3 design notes: PlayStation and Xbox importers

Status: design only. Nothing here is built yet. Until it is, PlayStation and
Xbox games are added by hand on the Sync page.

Both follow the pattern phase 2 set for Epic and GOG
(`gamemanager/importers/login.py`): a one-time sign-in from Settings on a phone
or PC, a pasted code, tokens kept only in the server's data volume
(`/data/tokens/<source>.json`, owner-only), refreshed on each sync, and plain
failure messages on the Sync page. Neither console maker publishes a library
API, so both importers are unofficial and may break.

The hard requirement for both is the same: **only games the user bought**. PS
Plus and Game Pass titles must never be imported.

## PlayStation (`psn`)

**Sign-in** (the flow the open-source `psnawp` library uses):

1. Settings links to playstation.com. The user signs in there, then opens
   `https://ca.account.sony.com/api/v1/ssocookie` in the same browser, which
   shows `{"npsso":"<64 characters>"}`.
2. The user pastes that into Settings (`extract_code` gets a new `npsso` field).
3. The server swaps the NPSSO for an authorisation code (Sony's
   `/api/authz/v3/oauth/authorize` with the PlayStation app's public client and
   the NPSSO as a cookie, read from the redirect), then for access and refresh
   tokens at `/api/authz/v3/oauth/token`. The NPSSO itself is not kept.
4. The refresh token lasts about two months. Auto-sync renews it; if it lapses,
   Settings shows EXPIRED OR REJECTED and the user pastes a new NPSSO.

**Owned games:** the PlayStation website's purchased-games list
(`web.np.playstation.com/api/graphql/v1/op`, operation
`getPurchasedGameList`, platforms PS4 and PS5, paged). Each entry has a name,
platform, product id and a `membership` field.

- Keep entries with `membership == "NONE"`. Drop `PS_PLUS` (and any other
  subscription value): that is the subscription filter.
- That call is a *persisted query* identified by a hash that Sony changes from
  time to time. Keep the hash in one constant and say so in the error message
  ("PlayStation changed its website; check for a GameManager update").
- Store link: `https://store.playstation.com/product/<productId>`.
- PS3 and Vita purchases are not in that list. Leave those to manual entries.

**DLC:** the purchased list mixes add-ons in. Its `entitlement` type can mark
them; otherwise match `"<base game> – <add-on>"` titles like GOG's
`guess_parent`. Verify on a real account before building.

**Wishlist:** the PS Store wishlist is another persisted GraphQL query. Treat it
as best effort, as Epic's is: a failure leaves owned games importing and adds
"Wishlist skipped" to the Sync message.

**Not used:** the trophy and "played titles" lists. They show what was played,
including PS Plus and free trials, not what was bought.

## Xbox (`xbox`)

**Sign-in** (Microsoft account OAuth, as `xbox-webapi-python` does):

1. The user registers a free personal app in the Microsoft Entra (Azure) portal
   once, with a redirect address of `http://localhost/gamemanager` (nothing
   needs to listen there), and puts its client ID in the server env file as
   `XBOX_CLIENT_ID` (a public client, so no secret). This keeps GameManager
   from borrowing another app's identity.
2. Settings links to Microsoft's sign-in page (`login.live.com`, scopes
   `Xboxlive.signin Xboxlive.offline_access`). After signing in, the browser
   lands on the localhost address, which fails to load; the user copies that
   address (it carries `code=`) and pastes it, exactly as for GOG.
3. The server swaps the code for Microsoft tokens, then for an Xbox Live user
   token (`user.auth.xboxlive.com`) and XSTS tokens (`xsts.auth.xboxlive.com`).
   Only the Microsoft refresh token needs keeping; the rest are re-made on
   each sync.

**Owned games:** this is the uncertain part, to prototype first.

- Preferred: the Microsoft Store collections service
  (`collections.mp.microsoft.com`, "query collections"), which lists
  entitlements with an acquisition type. Keep `Single` (bought); drop
  `Recurring` and other subscription types (Game Pass). It needs an XSTS token
  for the licensing relying party; confirm that a personal app may request it.
- Fallback: `titlehub.xboxlive.com` title history. It lists games played or
  installed, including Game Pass titles, so it can't tell bought from
  subscribed. If it is the only option, import it as "played" only after the
  user agrees, and say so on the Settings page. Do not ship it silently.
- Product details and store links: `displaycatalog.mp.microsoft.com` by
  product id; link `https://www.xbox.com/games/store/<slug>/<productId>`.

**Wishlist:** Microsoft's wishlist service is undocumented. Leave it out of
phase 3 unless the prototype finds a stable call.

**Not used:** OpenXBL (xbl.io). It is easy, but it sends the account's data
through a third-party service, which this project avoids.

## Shared work for phase 3

- `PlannedIntegration` entries for `psn` and `xbox` become `LoginImporter`
  subclasses. `login_steps`, `notes` and the Settings page come for free.
- `extract_code` learns the NPSSO JSON shape.
- Fixtures: made-up games only, including at least one PS Plus entry and one
  Game Pass entry that the tests prove are dropped.
- The CI checks (test, docker, Secrets and personal data) must pass; no real
  account ids, tokens, gamertags or library data in the repository.
