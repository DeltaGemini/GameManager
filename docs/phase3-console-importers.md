# PlayStation and Xbox importers

Status: built (`gamemanager/importers/psn.py`, `gamemanager/importers/xbox.py`).
Tested against made-up fixtures only; not yet tried on a real account. Both are
unofficial and may break. User-facing steps are in the README.

Both follow the pattern phase 2 set for Epic and GOG
(`gamemanager/importers/login.py`): a one-time sign-in from Settings on a phone
or PC, a pasted code, tokens kept only in the server's data volume
(`/data/tokens/<source>.json`, owner-only), refreshed on each sync, and plain
failure messages on the Sync page.

## PlayStation (`psn`)

**Sign-in** (as the open-source psn-api and psnawp libraries do):

1. Settings links to playstation.com. The user signs in, then opens
   `https://ca.account.sony.com/api/v1/ssocookie` in the same browser, which
   shows `{"npsso":"<64 characters>"}`, and pastes it (`code_field = "npsso"`).
2. The server swaps the NPSSO for an authorisation code
   (`/api/authz/v3/oauth/authorize` with the PlayStation app's public client and
   the NPSSO as a cookie, read from the 302 redirect), then for access and
   refresh tokens at `/api/authz/v3/oauth/token`. The NPSSO is not kept.
3. The refresh token lasts about two months (`refresh_expires_at`). Each sync
   renews the access token; when the refresh token lapses, Settings shows
   EXPIRED OR REJECTED and the user pastes a new NPSSO.

**Bought games:** `web.np.playstation.com/api/graphql/v1/op`, persisted query
`getPurchasedGameList` (hash in `PURCHASED_HASH`, taken from psn-api 2.18),
platforms PS4 and PS5, 24 per page, following `pageInfo`.

- Keep `membership == "NONE"`; drop `PS_PLUS` and anything else (counted in the
  Sync message).
- PS4 and PS5 versions share a `conceptId`, which is the external id; the
  platform shows "PS5, PS4".
- Store link: `store.playstation.com/concept/<conceptId>` (or `/product/<id>`).
- `image.url` is offered as a cover, after IGDB in `ART_ORDER` since it is a
  square icon.
- Sony changes the hash now and then. A GraphQL error or a missing
  `purchasedTitlesRetrieve` gives "PlayStation changed its website; check for a
  GameManager update".

**Not available:** add-ons (the purchased list has games only), the PS Store
wishlist (no known stable persisted query), PS3 and Vita purchases. The trophy
and "played" lists are not used: they include PS Plus and trials.

## Xbox (`xbox`)

**Finding during the build:** the Microsoft Store collections service
(`collections.mp.microsoft.com`) only answers a publisher about its own
products, so no app can list everything an account bought. The only list a
Microsoft account can read is its **title history** (`titlehub.xboxlive.com`).

**Sign-in** (as the Xbox app and open-source Xbox Live libraries do):

1. Settings links to `login.live.com/oauth20_authorize.srf` with the Xbox app's
   public client ID, scope `service::user.auth.xboxlive.com::MBI_SSL` and
   `response_type=token` (as XboxReplay's xboxlive-auth does). The browser
   lands on `login.live.com/oauth20_desktop.srf#access_token=...&refresh_token=...`;
   the user pastes that address. (Asking this client for a `code` was the
   first design; Microsoft refused those codes at the token endpoint.)
2. The server checks the new login with Xbox Live before keeping it (access
   and refresh tokens only), and refreshes it at `oauth20_token.srf`. A pasted
   `?code=` address (own Entra app) is still swapped there. Microsoft's
   `error` / `error_description` and XSTS `XErr` are shown in Settings and
   logged, with anything token-like cut out.
3. Each sync makes an Xbox Live user token (`RpsTicket` `t=<token>`) and an XSTS
   token for `http://xboxlive.com`. Neither is stored. XSTS `XErr` codes (no
   Xbox profile, child account, country) get plain messages.
4. `XBOX_CLIENT_ID` (env file) swaps in the user's own Entra app; a GUID client
   uses scope `XboxLive.signin offline_access` and `d=<token>`. Untested.

**Games:** `titlehub.xboxlive.com/users/xuid(<xuid>)/titles/titlehistory/
decoration/Detail,GamePass,Image,ProductId`.

- Keep `type == "Game"` on Xbox Series, Xbox One, Xbox 360 or PC; drop apps and
  phone-only titles.
- Drop titles with `gamePass.isGamePass` unless the Xbox-only option
  "Include Game Pass games" is on (`Importer.extra_options`, stored with the
  wishlist and DLC choices). This also drops bought games that are in Game
  Pass; Settings and the README say so.
- External id: `titleId`. Store link: `microsoft.com/store/productId/<id>`, or
  an xbox.com search when there is no product id.
- Pictures from `images` (BoxArt, SuperHeroArt, Logo, Screenshot; `http://`
  turned into `https://`); description, developer, genres and year from
  `detail`.

**Not available:** add-ons and the wishlist.

**Not used:** OpenXBL (xbl.io). It sends the account's data through a
third-party service, which this project avoids.

## Fixtures

Made-up games only (`tests/fixtures/psn_purchased_page*.json`,
`tests/fixtures/xbox_titlehub.json`), including a PS Plus entry and a Game Pass
entry that the tests prove are dropped.
