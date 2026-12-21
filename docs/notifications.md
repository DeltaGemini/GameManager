# Notifications and price alerts (ntfy)

Back to the [README](../README.md).

## Notifications (ntfy)

GameManager sends alerts the same way the Ops hub does: a plain POST to your
ntfy server's topic. In **Settings › Notifications** enter the server address
(your own, or `https://ntfy.sh`), the topic, an access token if the server
needs one, and optionally GameManager's own address so tapping an alert opens
the right page; then press **Save and send test**. The values can also come from
the env file (`NTFY_URL`, `NTFY_TOPIC`, `NTFY_TOKEN`, `GM_URL`). Like other keys
they are kept in the owner-only settings file and never shown again; the topic
is treated as secret too.

Alerts are sent only when something changes, so an hourly schedule doesn't
repeat them: a login that needs signing in again (high priority), a sync that
starts failing, the same integration working again, and wishlist price drops.
A summary after every scheduled sync can be switched on too. Each kind has its
own switch.

**Digest**: under **How often**, choose **Daily digest** or **Weekly digest**
to get one message with everything since the last one, at the time (and, for
weekly, the day) you pick, in GameManager's time zone. Alerts wait on the
server until then; an empty digest is not sent, and if the ntfy server can't
be reached the alerts are kept for the next one. **Send login problems
straight away** (on by default) still sends an expired login or rejected key at
once. **Send waiting alerts now** sends what is held without waiting, and going
back to **Straight away** sends anything held.

**On your phone**: install the ntfy app (Android: Google Play or F-Droid;
iPhone: App Store), press **+** and type the same topic. For your own server,
tick **Use another server** and enter its address; if it needs a login, add
the user or token under the app's Settings › Manage users. Then press **Save
and send test** in GameManager.

**Price alerts**: on a wishlist game's page, fill in "Tell me when it costs
less than" (in the currency of Settings › Prices). After each scheduled sync the
prices of games with an alert are looked up, and when the cheapest store price
falls below yours you get an alert that opens the store page. It is sent once;
again only if the price drops further, or after it went back up and drops
again. Settings › Prices lists every alert.
