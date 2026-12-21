# Store integrations

Set each store up from **Settings** in GameManager. Back to the [README](../README.md).

## Steam

1. Create a Web API key at <https://steamcommunity.com/dev/apikey>.
2. For `STEAM_ACCOUNT_ID`, use your 17-digit Steam account number, your
   profile address, or your custom profile name. GameManager works out the
   number from any of these.
3. In Steam, Profile → Privacy Settings, set **Game details** so the API can
   read it: set it to Public.
4. In GameManager, open **Settings → Steam**, type both in and press **Save and
   test**. (Or put them in `.env` as `STEAM_API_KEY` and `STEAM_ACCOUNT_ID`.)

Owned games and the wishlist are imported. The public Web API does not list
which DLC you own. DLC lists from IGDB still appear on the game page, marked
**not known** for games you own only on stores that can't say (Steam, Xbox,
Nintendo); press **I own it** on the ones you have and GameManager remembers.
Wishlisted DLC is shown under its base game.

## Epic Games (unofficial)

No env values needed. In GameManager, open **Settings → Epic Games**:

1. Press **Open Epic sign-in**. Epic's own page opens in a new tab (a phone
   works fine).
2. Sign in. Epic then shows a short page of text containing
   `"authorizationCode":"…"`.
3. Copy the code (or the whole page), paste it into the box in Settings and
   press **Connect** within a few minutes. The first sync starts by itself.

Owned games and DLC come from Epic's library, names from Epic's public
catalogue (cached in the data volume so later syncs are quick), and the
wishlist from Epic's store. Unreal Engine marketplace items and mods are left
out. Store links go to the game's Epic page, or to an Epic store search when
Epic doesn't say which page it is.

The login refreshes itself on every sync, so with auto-sync on it keeps
working. If auto-sync is off for several weeks, or you change your Epic
password, Settings shows **EXPIRED OR REJECTED**: repeat the three steps.
**Disconnect** deletes the login from the server (tick the box to also remove
the imported games). If Epic ever changes its launcher client, set
`EPIC_CLIENT_ID` and `EPIC_CLIENT_SECRET` in the env file to the new public
values.

## GOG (unofficial)

No env values needed. In GameManager, open **Settings → GOG**:

1. Press **Open GOG sign-in** and sign in to GOG in the new tab.
2. The tab lands on a mostly blank page whose address starts with
   `embed.gog.com/on_login_success` and contains `code=`.
3. Copy that whole address, paste it into Settings and press **Connect**
   within a few minutes.

Owned games and DLC come from your GOG account, names and store pages from
GOG's public catalogue, and the wishlist from your GOG account. Bundles
(packs) are left out, since the games in them are listed on their own. DLC is
shown under its base game. `GOG_CLIENT_ID` and `GOG_CLIENT_SECRET` can
override GOG Galaxy's public client if GOG changes it.

## PlayStation (unofficial)

No env values needed. In GameManager, open **Settings → PlayStation**:

1. Press **Open playstation.com** and sign in to your PlayStation account.
2. In the same browser, open `https://ca.account.sony.com/api/v1/ssocookie`.
   It shows one line, `{"npsso":"…"}`, with 64 letters and digits.
3. Copy that line (or just the 64 characters), paste it into Settings and
   press **Connect**.

Treat the NPSSO like a password. The server swaps it for a PlayStation login
straight away and does not keep it. The login lasts about two months and is
renewed on each sync; if it lapses, Settings says so and you paste a new NPSSO.

Games come from the "Purchased" list of the PlayStation website (PS4 and
PS5). Games you got through PS Plus are left out, and the PS4 and PS5
versions of one game are shown as one. Bought add-ons (DLC) come from the
PlayStation app's list of things you own (as the open-source psnawp reads it)
and are shown under their game; add-ons from PS Plus, in-game currency and
anything inactive are left out. If that list can't be read, games still import
and the sync says add-ons were skipped. PS3 and Vita purchases and the
PlayStation Store wishlist are not available: add those by hand if you want
them. Store links go to the game's PlayStation Store page. PlayStation's own
picture is a square icon, so IGDB's box art is preferred when IGDB is on.

## Xbox (unofficial)

No env values needed. In GameManager, open **Settings → Xbox**:

1. Press **Open Microsoft sign-in** and sign in with the Microsoft account you
   use on Xbox.
2. The tab lands on a blank page whose address starts with
   `login.live.com/oauth20_desktop.srf` and contains `code=`.
3. Copy that whole address, paste it into Settings and press **Connect**
   within a few minutes.

Microsoft has no API that lists the games an account bought, so GameManager
reads your **Xbox title history** (the Xbox app's "My games"): games played or
installed on Xbox or Windows with that account. That means:

- a game you bought but never started may be missing (add it by hand);
- games Xbox marks as in Game Pass are left out, including ones you also
  bought. Switch on **Include Game Pass games** under "What to import" to keep
  them;
- apps and phone-only titles are left out. Add-ons and the Xbox wishlist are
  not available.

Names, box art, banners, logos, screenshots, descriptions, developers and
release years come from Xbox along with the list. Store links go to the
game's Microsoft Store page. GameManager signs in with the Xbox app's public
client. After signing in, the browser lands on a blank
`login.live.com/oauth20_desktop.srf#access_token=...` page: paste that whole
(long) address into Settings. If the sign-in fails, Settings shows
Microsoft's own reason, and the container log has it too. `XBOX_CLIENT_ID` in the env file swaps in your own Microsoft (Entra)
app's client ID instead (redirect address
`https://login.live.com/oauth20_desktop.srf`, personal Microsoft accounts;
not yet tried with a real app).

## Nintendo Account (unofficial)

No env values needed. In GameManager, open **Settings → Nintendo Account**:

1. Press **Open Nintendo sign-in** and sign in to your Nintendo Account (a PC
   browser is easiest).
2. A page with a red **Select this account** button appears. Don't press it:
   right-click it (long-press on a phone) and choose **Copy link address**.
   The link starts with `npf`, a string of letters and `://auth#`.
3. Paste it into Settings and press **Connect** within a few minutes. The link
   works once.

The server swaps the link's one-time code for a Nintendo session that lasts
about two years and keeps it in the data volume. GameManager signs in as
Nintendo's own Store app, the same way Playnite's Nintendo add-on and other
open-source tools do. Nintendo's terms don't allow that; no bans have been
reported, but use it at your own risk. When the session lapses, sync stops
with a "sign in again" message (and an ntfy alert, if set up).

Each sync reads two lists and joins them:

- **Virtual Game Cards** (the Nintendo Account portal's list): every game
  with a digital licence, played or not, Switch and Switch 2. It needs the
  account's country, which comes with the sign-in. Cards that only hold
  add-ons (DLC for a game on a cartridge) are skipped. If Nintendo changes
  this list and sync keeps failing, switch off **Digital library** under
  "What to import" to carry on with the play history alone.
- **Play history** (the Nintendo Store app's): every game launched on the
  account, cartridges included, with minutes played and the last time played.
  A game here with no Virtual Game Card was most likely played from a
  cartridge (free games show up the same way).

Nintendo Switch Online apps (NES, SNES and the other classics) come with the
subscription and are left out. There are no purchase dates, wishlist or add-on
list. Pictures and details come from Nintendo's European store search, as for
the Switch list. Cartridges you have never played aren't in either list: add
them by hand or with the Switch list below.

## Ubisoft Connect, EA app and Switch lists

Ubisoft, EA and Nintendo have no API to read a library from, so these take a
list. In **Settings → Ubisoft Connect** (or EA app, or Nintendo Switch),
upload a CSV or JSON file. Uploading again replaces the list: games missing
from the new file leave the library, and games you added by hand stay.

CSV columns, in any order, with a header row (only `title` is required; a
file of bare titles with no header also works):

| Column | Values |
| --- | --- |
| `title` | The game's name |
| `status` | `owned` (default) or `wishlist` |
| `type` | `game` (default) or `dlc` |
| `base_game` | For DLC: the base game's title (from any store) |
| `store_url` | The game's store page, `https://` only (optional) |
| `platform` | Such as `Cartridge` or `Digital` (optional) |

JSON is a list of objects with the same keys, or `{"games": [...]}`. Settings
has a template to download. Ubisoft games without a `store_url` link to a
Ubisoft Store search.

Switch games can also still be added one at a time with **Add a game by
hand** on the Sync page.

RetroManager has [its own page](retromanager.md). Art and details sources are in [art-metadata.md](art-metadata.md).
