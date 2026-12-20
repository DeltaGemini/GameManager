"""Running importers, recording their status, and the background schedule."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

from .art.service import ArtService
from .art.store import ArtStore
from .config import Config
from .db import Database
from .importers import IMPORTERS, extra_defaults, source_info
from .importers.base import Importer, ImporterError, ImportOptions
from .library import Library
from .metadata.igdb import META_VERSION, IGDBClient
from .notify import (
    DIGEST_DAY_SETTING,
    DIGEST_TIME_SETTING,
    KINDS_SETTING,
    LAST_DIGEST_SETTING,
    LINK_KEY,
    NOTIFY_KEY,
    DigestQueue,
    Notifier,
    NotifyError,
)
from .prices.alerts import PriceAlerts
from .prices.regions import money
from .prices.service import PRICES_KEY, PriceService
from .protondb import PROTONDB_KEY, ProtonDBError, ProtonDBService
from .settings_store import Settings, schedule_zone

log = logging.getLogger("gamemanager.sync")
# httpx logs every request address at INFO. Some sign-in calls carry a one-time
# code or a token in the address, so keep its request log quiet.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

META_KEY = "meta"
ART_KEY = "art"
# Sync attempts kept per store for the Sync page's history.
RUNS_KEPT = 10


def unexpected(exc: BaseException) -> str:
    """What the page says about an error GameManager didn't expect. The
    traceback goes to the container log; the page never shows the details,
    which can hold a key or an address."""
    return (
        f"Unexpected error ({type(exc).__name__}). The details are in the container log "
        "(docker logs gamemanager)."
    )


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


class SyncService:
    def __init__(
        self, config: Config, db: Database, client_factory: Callable[[], httpx.Client] | None = None
    ):
        self.config = config
        self.db = db
        self.library = Library(db)
        self.settings = Settings(db)
        self._client_factory = client_factory or (lambda: httpx.Client(timeout=30.0))
        self._running: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.art_store = ArtStore(db, config.data_dir)
        self.art = ArtService(db, self.art_store, self.settings, self._client_factory, config=config)
        self.art.should_stop = self._stop.is_set
        self._art_idle = threading.Event()
        self._art_idle.set()
        self.prices = PriceService(db, self.settings, config, self._client_factory)
        self.prices.should_stop = self._stop.is_set
        self.notifier = Notifier(
            config,
            self._client_factory,
            choices=lambda: self.settings.get(KINDS_SETTING),
            queue=DigestQueue(db),
            setting=self.settings.get,
        )
        self.price_alerts = PriceAlerts(db)
        self.prices.on_game_price = self._price_checked
        self.protondb = ProtonDBService(db, self.settings, self._client_factory)
        self.protondb.should_stop = self._stop.is_set

    # ------------------------------------------------------------- importers
    def importer(self, key: str) -> Importer:
        return IMPORTERS[key](self.config, self._client_factory)

    def igdb(self) -> IGDBClient:
        return IGDBClient(self.config, self._client_factory)

    def state(self, key: str) -> dict:
        row = self.db.one("SELECT * FROM integration_state WHERE source = ?", (key,))
        if row is None:
            return {"status": "never", "message": None, "last_sync_at": None, "last_count": None}
        return dict(row)

    def _record(
        self, key: str, status: str, message: str | None, count: int | None = None, synced: bool = False
    ) -> None:
        self.db.execute(
            "INSERT INTO integration_state(source, status, message, last_sync_at, last_count) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET status = excluded.status, "
            "message = excluded.message, "
            "last_sync_at = COALESCE(excluded.last_sync_at, integration_state.last_sync_at), "
            "last_count = COALESCE(excluded.last_count, integration_state.last_count)",
            (key, status, message, _now() if synced else None, count),
        )

    def _log_run(
        self,
        key: str,
        started: float,
        ok: bool,
        message: str,
        count: int | None = None,
        auth: bool = False,
    ) -> None:
        """Keep one sync attempt for the health view: its result, and the last
        failure, which stays on show after a later sync works."""
        at = datetime.fromtimestamp(started, UTC).strftime("%Y-%m-%d %H:%M:%S")
        with self.db.tx() as con:
            con.execute(
                "INSERT INTO sync_runs(source, started_at, seconds, ok, auth, item_count, message) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, at, round(time.time() - started, 1), int(ok), int(auth), count, message),
            )
            con.execute(
                "DELETE FROM sync_runs WHERE source = ? AND id NOT IN "
                "(SELECT id FROM sync_runs WHERE source = ? ORDER BY id DESC LIMIT ?)",
                (key, key, RUNS_KEPT),
            )
            con.execute("INSERT OR IGNORE INTO integration_state(source) VALUES (?)", (key,))
            if ok:
                con.execute(
                    "UPDATE integration_state SET last_ok_at = ?, fail_streak = 0 WHERE source = ?",
                    (_now(), key),
                )
            else:
                con.execute(
                    "UPDATE integration_state SET last_error = ?, last_error_at = ?, "
                    "fail_streak = COALESCE(fail_streak, 0) + 1 WHERE source = ?",
                    (message, _now(), key),
                )

    def runs(self, key: str, limit: int = RUNS_KEPT) -> list[dict]:
        """The newest sync attempts of one store, newest first."""
        return [
            dict(r)
            for r in self.db.query(
                "SELECT started_at, seconds, ok, auth, item_count, message FROM sync_runs "
                "WHERE source = ? ORDER BY id DESC LIMIT ?",
                (key, limit),
            )
        ]

    def mark(self, key: str, status: str, message: str | None) -> None:
        """Set an integration's status and message, keeping its last sync time."""
        self.db.execute(
            "INSERT INTO integration_state(source, status, message) VALUES (?, ?, ?) "
            "ON CONFLICT(source) DO UPDATE SET status = excluded.status, message = excluded.message",
            (key, status, message),
        )

    def is_running(self, key: str) -> bool:
        return key in self._running

    def sync(self, key: str) -> tuple[bool, str]:
        extras = extra_defaults(key)
        opts = self.settings.integration(key, extras)
        if not opts["enabled"]:
            return False, "This integration is switched off."
        with self._lock:
            if key in self._running:
                return False, "Already syncing."
            self._running.add(key)
        before = self.state(key)["status"]
        started = time.time()
        try:
            imp = self.importer(key)
            items = imp.fetch(
                ImportOptions(
                    wishlist=opts["wishlist"] and imp.supports_wishlist,
                    dlc=opts["dlc"],
                    extras={name: opts[name] for name in extras},
                )
            )
            if not opts["dlc"]:
                items = [i for i in items if i.kind != "dlc"]
            result = self.library.apply_import(key, items)
            msg = f"Synced: {result.added} new, {result.updated} updated, {result.removed} removed."
            for warning in getattr(imp, "warnings", []):
                msg += f" {warning}"
            self._record(key, "ok", msg, count=len(items), synced=True)
            self._log_run(key, started, True, msg, count=len(items))
            self.alert_change(key, before, "ok", msg)
            return True, msg
        except ImporterError as exc:
            status = "auth_error" if exc.auth else "error"
            self._record(key, status, str(exc))
            self._log_run(key, started, False, str(exc), auth=exc.auth)
            self.alert_change(key, before, status, str(exc))
            return False, str(exc)
        except Exception as exc:  # keep the scheduler alive; never log secrets
            log.exception("Importer %s failed", key)
            msg = unexpected(exc)
            self._record(key, "error", msg)
            self._log_run(key, started, False, msg)
            self.alert_change(key, before, "error", msg)
            return False, msg
        finally:
            self._running.discard(key)

    # ---------------------------------------------------------------- alerts
    def alert_change(self, key: str, before: str, after: str, message: str) -> None:
        """Tell the owner through ntfy when an integration starts failing, or works
        again. Only on a change, so an hourly schedule doesn't repeat the alert."""
        if before == after:
            return
        label = "IGDB" if key == META_KEY else source_info(key)["label"]
        where = f"/settings?i={key}"
        if after == "auth_error":
            self.notifier.send(
                f"{label}: sign in again",
                f"{message}\nOpen GameManager › Settings › {label} to fix it.",
                kind="login",
                priority="high",
                tags=["key"],
                click=self.link(where),
            )
        elif after == "error":
            self.notifier.send(
                f"{label} sync failed",
                f"{message}\nGameManager tries again at the next scheduled sync.",
                kind="sync",
                priority="default",
                tags=["warning"],
                click=self.link("/sync"),
            )
        elif after == "ok" and before in ("error", "auth_error"):
            self.notifier.send(
                f"{label} works again",
                message,
                kind="login" if before == "auth_error" else "sync",
                priority="low",
                tags=["white_check_mark"],
                click=self.link("/sync"),
            )

    def _price_checked(self, game, payload: dict) -> None:
        drop = self.price_alerts.check(game.id, game.title, payload)
        if drop is None:
            return
        price = money(drop.price, drop.currency, drop.currency)
        where = f" on {drop.store}" if drop.store else ""
        self.notifier.send(
            f"{drop.title}: {price}{where}",
            f"Below your price of {money(drop.target, drop.currency, drop.currency)}. "
            "It's on your wishlist in GameManager.",
            kind="price",
            priority="high",
            tags=["moneybag"],
            click=drop.url if drop.url.startswith("https://") else self.link(f"/game/{drop.game_id}"),
        )

    def check_price_alerts(self) -> int:
        """Look up the prices of every wishlist game with a price alert. Run after
        the scheduled sync; only those games are asked about. Returns how many."""
        ids = set(self.price_alerts.game_ids())
        if not ids:
            return 0
        with self._lock:
            if PRICES_KEY in self._running:
                return 0
            self._running.add(PRICES_KEY)
        try:
            games = [g for g in self.library.all_games() if g.id in ids and g.wishlist_only]
            return self.prices.refresh_wishlist(games)
        except Exception:
            log.exception("Checking prices for price alerts failed")
            return 0
        finally:
            self._running.discard(PRICES_KEY)

    def link(self, path: str) -> str | None:
        """A link back to a GameManager page, when its address is set in Settings."""

        base = self.config.secret(LINK_KEY).rstrip("/")
        return base + path if base.startswith(("http://", "https://")) else None

    def test(self, key: str) -> tuple[bool, str]:
        try:
            msg = self.igdb().test() if key == META_KEY else self.importer(key).test()
            if key == META_KEY:
                self._record(key, "ok", msg)
            elif self.state(key)["status"] in ("auth_error", "error"):
                self.mark(key, "never", None)  # it works now; the old error no longer applies
            return True, msg
        except ImporterError as exc:
            self._record(key, "auth_error" if exc.auth else "error", str(exc))
            return False, str(exc)
        except Exception as exc:  # a test must never become a server error; never log secrets
            log.exception("Testing %s failed", key)
            msg = unexpected(exc)
            self._record(key, "error", msg)
            return False, msg

    def sync_all(self) -> dict[str, tuple[bool, str]]:
        results = {}
        for key, cls in IMPORTERS.items():
            if self.settings.integration(key)["enabled"] and cls(self.config).is_configured():
                results[key] = self.sync(key)
        self.fetch_art()
        self.fetch_protondb()
        return results

    # --------------------------------------------------------------- protondb
    def fetch_protondb(self, force: bool = False) -> None:
        """Linux ratings for PC games whose kept rating is missing or out of date."""
        if not self.protondb.enabled:
            return
        with self._lock:
            if PROTONDB_KEY in self._running:
                return
            self._running.add(PROTONDB_KEY)
        try:
            self.mark(PROTONDB_KEY, "running", f"Started {_now()} UTC.")
            done, failed = self.protondb.refresh(self.library.all_games(), force=force)
            msg = f"Looked up {done} games." + (
                f" {failed} failed; they are tried again next time." if failed else ""
            )
            self._record(PROTONDB_KEY, "ok", msg, count=done, synced=True)
        except Exception as exc:
            log.exception("ProtonDB look-ups failed")
            self._record(
                PROTONDB_KEY,
                "error",
                f"Stopped: {exc}" if isinstance(exc, ProtonDBError) else unexpected(exc),
            )
        finally:
            self._running.discard(PROTONDB_KEY)

    # ------------------------------------------------------------------ art
    def fetch_art(self) -> None:
        """Store details and pictures, with IGDB between them filling what the stores lack.

        Works in batches until no game is waiting, or until a batch gets no further
        (a store limiting requests). While it runs its status is "running", so if the
        container is stopped part way, the next start sees that and carries on."""
        with self._lock:
            if ART_KEY in self._running:
                return
            self._running.add(ART_KEY)
            self._art_idle.clear()
        try:
            if not self.art.enabled:
                return
            self.mark(ART_KEY, "running", f"Started {_now()} UTC.")
            looked = saved = 0
            pending = self.art.pending()
            while True:
                looked += self.art.collect()
                if self.settings.get("metadata_enabled") and not self._stop.is_set():
                    self.fetch_metadata()
                saved += self.art.download()
                before, pending = pending, self.art.pending()
                if self._stop.is_set() or not pending or pending >= before:
                    break
            msg = f"Looked up {looked} games and saved {saved} pictures."
            if self._stop.is_set() and pending:
                self.mark(
                    ART_KEY,
                    "interrupted",
                    f"{msg} GameManager was stopped with {pending} games left; "
                    "it carries on when it starts again.",
                )
                return
            if pending:
                msg += f" {pending} games wait for the next run."
            self._record(ART_KEY, "ok", msg, synced=True)
        except Exception as exc:  # keep the scheduler alive
            log.exception("Fetching art failed")
            self._record(ART_KEY, "error", f"Unexpected error: {type(exc).__name__}")
        finally:
            self._running.discard(ART_KEY)
            self._art_idle.set()

    def art_interrupted(self) -> bool:
        """True when the last art run didn't finish: GameManager was stopped (or the
        container recreated) while it ran."""
        return self.state(ART_KEY)["status"] in ("running", "interrupted") and not self.is_running(ART_KEY)

    def resume_art(self) -> bool:
        """Carry on with an art run cut short by a restart. Returns True if it ran."""
        if not self.art_interrupted():
            return False
        if not self.art.enabled:
            self.mark(ART_KEY, "never", None)
            return False
        log.info("Carrying on with pictures and details left from before the restart")
        self.fetch_art()
        return True

    # -------------------------------------------------------------- metadata
    def fetch_metadata(self, limit: int = 50) -> int:
        client = self.igdb()
        if not client.is_configured():
            return 0
        done = 0
        started = time.time()
        try:
            for row in self.library.games_needing_metadata(limit, META_VERSION):
                if self._stop.is_set():
                    break
                # Matched before: ask for that game again, so a match picked by hand sticks.
                meta = client.game(row["igdb_id"]) if row["igdb_id"] else client.lookup(row["title"])
                if meta is None:
                    self.db.execute(
                        "UPDATE games SET metadata_at = datetime('now'), meta_version = ? WHERE id = ?",
                        (META_VERSION, row["id"]),
                    )
                    continue
                self.library.set_metadata(
                    row["id"],
                    igdb_id=meta.igdb_id,
                    year=meta.year,
                    genre=meta.genre,
                    developer=meta.developer,
                    description=meta.description,
                    cover_url=meta.cover_url,
                    dlc=meta.dlc if self.settings.integration(META_KEY)["dlc"] else [],
                    images=meta.images,
                    release_date=meta.release_date,
                    genres=meta.genres,
                    rating=meta.rating,
                    rating_count=meta.rating_count,
                    similar=meta.similar,
                    version=META_VERSION,
                )
                done += 1
                time.sleep(0.3)  # IGDB allows 4 requests a second
            self._record(META_KEY, "ok", f"Fetched details for {done} games.", synced=True)
            self._log_run(META_KEY, started, True, f"Fetched details for {done} games.", count=done)
        except ImporterError as exc:
            before = self.state(META_KEY)["status"]
            status = "auth_error" if exc.auth else "error"
            self._record(META_KEY, status, str(exc))
            self._log_run(META_KEY, started, False, str(exc), auth=exc.auth)
            self.alert_change(META_KEY, before, status, str(exc))
        return done

    # -------------------------------------------------------------- schedule
    def due(self, now: datetime | None = None) -> bool:
        hours = int(self.settings.get("sync_hours") or 0)
        if hours <= 0:
            return False
        now = now or datetime.now(UTC)
        last = self.settings.get("last_auto_sync")
        if not last:
            return True
        last_at = datetime.fromisoformat(last)
        if hours == 24:
            return last_at < self.last_slot(now)
        return now - last_at >= timedelta(hours=hours)

    def last_slot(self, now: datetime) -> datetime:
        """The latest time the nightly sync was due, at or before now, in UTC."""
        tz = schedule_zone(self.settings)
        hh, mm = (int(x) for x in str(self.settings.get("sync_time")).split(":"))
        local = now.astimezone(tz)
        slot = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if slot > local:
            slot = (local - timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        return slot.astimezone(UTC)

    def next_sync(self, now: datetime | None = None) -> datetime | None:
        """When the schedule runs next (UTC), or None when it is off."""
        hours = int(self.settings.get("sync_hours") or 0)
        if hours <= 0:
            return None
        now = now or datetime.now(UTC)
        if self.due(now):
            return now
        if hours == 24:
            return self.last_slot(now + timedelta(days=1, minutes=1))
        return datetime.fromisoformat(self.settings.get("last_auto_sync")) + timedelta(hours=hours)

    def scheduled_sync(self) -> None:
        """The automatic sync: every integration, then a summary if asked for."""
        self.settings.set("last_auto_sync", datetime.now(UTC).isoformat())
        results = self.sync_all()
        self.check_price_alerts()
        if results:
            failed = [k for k, (ok, _m) in results.items() if not ok]
            lines = [f"{source_info(k)['label']}: {m}" for k, (_ok, m) in results.items()]
            title = "Sync finished" if not failed else f"Sync finished, {len(failed)} failed"
            self.notifier.send(
                title,
                "\n".join(lines)[:3500],
                kind="synced",
                priority="low",
                tags=["arrows_counterclockwise"],
                click=self.link("/sync"),
            )

    # ---------------------------------------------------------------- digest
    def digest_slot(self, now: datetime) -> datetime:
        """The latest time the digest was due, at or before now, in UTC: daily at
        the digest time, or weekly on the chosen day too, in the schedule's zone."""
        tz = schedule_zone(self.settings)
        try:
            hh, mm = (int(x) for x in str(self.notifier.option(DIGEST_TIME_SETTING)).split(":"))
        except ValueError:
            hh, mm = 18, 0
        local = now.astimezone(tz)
        slot = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if slot > local:
            slot -= timedelta(days=1)
        if self.notifier.digest_mode == "weekly":
            day = int(self.notifier.option(DIGEST_DAY_SETTING) or 0) % 7
            slot -= timedelta(days=(slot.weekday() - day) % 7)
        return slot.astimezone(UTC)

    def next_digest(self, now: datetime | None = None) -> datetime | None:
        """When the next digest goes out (UTC), or None when alerts go straight away."""
        mode = self.notifier.digest_mode
        if mode == "instant":
            return None
        now = now or datetime.now(UTC)
        return self.digest_slot(now + timedelta(days=7 if mode == "weekly" else 1, minutes=1))

    def digest_due(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        mode = self.notifier.digest_mode
        if mode == "instant":
            # Alerts held before switching back to "straight away" go out now
            # (tried again every 10 minutes if the server won't take them).
            if self.notifier.queue is None or not self.notifier.queue.count():
                return False
            last = self.settings.get(LAST_DIGEST_SETTING)
            return not last or now - datetime.fromisoformat(last) >= timedelta(minutes=10)
        last = self.settings.get(LAST_DIGEST_SETTING)
        if not last:
            # First time in digest mode: start counting from now.
            self.settings.set(LAST_DIGEST_SETTING, now.isoformat())
            return False
        return datetime.fromisoformat(last) < self.digest_slot(now)

    def send_digest(self, now: datetime | None = None) -> int:
        """Send the held alerts as one message. Returns how many were sent.
        Records the result like a test message; failures are kept for next time."""
        now = now or datetime.now(UTC)
        period = {"daily": "today", "weekly": "this week"}.get(self.notifier.digest_mode, "while held")
        self.settings.set(LAST_DIGEST_SETTING, now.isoformat())
        if not self.notifier.configured:
            return 0
        try:
            sent = self.notifier.send_digest(period, click=self.link("/sync"))
        except NotifyError as exc:
            log.warning("Digest not sent: %s", exc)
            self._record(NOTIFY_KEY, "error", f"Digest not sent: {exc}")
            return 0
        if sent:
            self._record(NOTIFY_KEY, "ok", f"Digest of {sent} sent.")
        return sent

    def start(self) -> None:
        if self._thread is not None:
            return
        # Nothing is running yet, so anything half written is left from before.
        self.art_store.remove_partial()
        self._thread = threading.Thread(target=self._loop, name="gm-sync", daemon=True)
        self._thread.start()

    def stop(self, wait: float = 5.0) -> None:
        """Ask the background work to stop, and give an art run a moment to end
        cleanly between two games (Docker allows 10 seconds before it kills)."""
        self._stop.set()
        self._art_idle.wait(wait)

    def _loop(self) -> None:
        self._stop.wait(15)
        if not self._stop.is_set() and self.art_interrupted() and not self.due():
            # A scheduled sync runs the art job itself, so only resume here otherwise.
            self.run_in_background(self.resume_art)
        while not self._stop.is_set():
            try:
                if self.due():
                    self.scheduled_sync()
            except Exception:
                log.exception("Scheduled sync failed")
            try:
                if self.digest_due():
                    self.send_digest()
            except Exception:
                log.exception("Notification digest failed")
            self._stop.wait(60)

    def refresh_wishlist_prices(self, force: bool = False) -> None:
        """Look up prices for every wishlist game (only those out of date, unless forced)."""
        with self._lock:
            if PRICES_KEY in self._running:
                return
            self._running.add(PRICES_KEY)
        try:
            games = [g for g in self.library.all_games() if g.wishlist_only]
            self.mark(PRICES_KEY, "running", f"Checking {len(games)} wishlist games.")
            asked = self.prices.refresh_wishlist(games, force=force)
            self._record(
                PRICES_KEY, "ok", f"Checked {asked} of {len(games)} wishlist games.", count=asked, synced=True
            )
        except Exception as exc:
            log.exception("Wishlist price check failed")
            self._record(PRICES_KEY, "error", f"Stopped: {type(exc).__name__}.")
        finally:
            self._running.discard(PRICES_KEY)

    def run_in_background(self, fn: Callable[[], object]) -> None:
        threading.Thread(target=fn, name="gm-sync-now", daemon=True).start()
