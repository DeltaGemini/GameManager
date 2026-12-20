"""Alerts through an ntfy server (https://ntfy.sh, or your own).

The same approach as the Ops hub: a plain POST of the message to
``<server>/<topic>``, with the title, priority and tags as headers and, when
the server needs one, ``Authorization: Bearer <token>``. Redirects are not
followed, so the token never goes anywhere but the server entered.

Instead of one message per event, alerts can be held and sent as one daily or
weekly digest (setting ``ntfy_digest``). Login problems can still go out
straight away (``ntfy_urgent_now``). Held alerts wait in the notify_queue table.

The server address, topic and token are entered in Settings › Notifications
(kept with the other connector values in the owner-only settings file) or come
from the env file: NTFY_URL, NTFY_TOPIC, NTFY_TOKEN. The topic is treated as
secret too: on a public server anyone who knows it can read the messages.
None of them is ever shown, logged or put in the library database.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from .config import Config
from .importers.base import Credential

log = logging.getLogger("gamemanager.notify")

URL_KEY = "NTFY_URL"
TOPIC_KEY = "NTFY_TOPIC"
TOKEN_KEY = "NTFY_TOKEN"  # noqa: S105 - the env variable's name, not a token
LINK_KEY = "GM_URL"
CREDENTIALS = (
    Credential(
        "Server address",
        URL_KEY,
        kind="url",
        hint="Your ntfy server, for example https://ntfy.example.internal, or https://ntfy.sh.",
    ),
    Credential(
        "Topic",
        TOPIC_KEY,
        hint="The topic you subscribed to in the ntfy app. On a public server, pick one nobody can guess.",
    ),
    Credential(
        "Access token",
        TOKEN_KEY,
        optional=True,
        hint="Only if your server needs one (ntfy token add). Starts with tk_.",
    ),
    Credential(
        "GameManager's address",
        LINK_KEY,
        optional=True,
        kind="url",
        hint="Optional. Tapping a notification opens this, for example http://gamemanager.example.internal:5001.",
    ),
)
NOTIFY_KEY = "ntfy"  # its integration_state row: the last send's result
KINDS_SETTING = "ntfy_kinds"
PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}

# Every kind of notification: id, label, hint, on unless turned off.
KINDS: list[tuple[str, str, str, bool]] = [
    ("login", "A login or key stops working", "A store login has expired or a key is rejected.", True),
    ("sync", "A sync fails", "And again when it works once more.", True),
    ("price", "A wishlist game drops below your price", "Set the price on the game's page.", True),
    ("synced", "Every scheduled sync", "A short summary after each automatic sync. Can be noisy.", False),
]
KIND_IDS = frozenset(k for k, _, _, _ in KINDS)

# Digest settings: mode (instant, daily, weekly), the local time it is sent, the
# weekday for weekly (0 = Monday), and whether login problems skip the wait.
DIGEST_SETTING = "ntfy_digest"
DIGEST_TIME_SETTING = "ntfy_digest_time"
DIGEST_DAY_SETTING = "ntfy_digest_day"
URGENT_SETTING = "ntfy_urgent_now"
LAST_DIGEST_SETTING = "ntfy_last_digest"
DIGEST_MODES = [
    ("instant", "Straight away", "One message for each event, as it happens."),
    ("daily", "Daily digest", "One message a day with everything since the last one."),
    ("weekly", "Weekly digest", "One message a week with everything since the last one."),
]
DIGEST_MODE_IDS = frozenset(k for k, _, _ in DIGEST_MODES)
DIGEST_DEFAULTS = {
    DIGEST_SETTING: "instant",
    DIGEST_TIME_SETTING: "18:00",
    DIGEST_DAY_SETTING: 6,
    URGENT_SETTING: True,
}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MAX_QUEUED = 200  # oldest dropped beyond this
DIGEST_CHARS = 3500  # ntfy shows up to 4096 bytes as text
KIND_HEADINGS = {"login": "Logins", "sync": "Syncs", "price": "Price drops", "synced": "Scheduled syncs"}


def is_urgent(kind: str | None, priority: str) -> bool:
    """Alerts that shouldn't wait for a digest: a login or key that stopped working."""
    return kind == "login" and priority in ("high", "urgent")


class DigestQueue:
    """Alerts held for the next digest, in the library database."""

    def __init__(self, db):
        self.db = db

    def add(self, kind: str | None, title: str, message: str, priority: str) -> None:
        self.db.execute(
            "INSERT INTO notify_queue(kind, title, message, priority) VALUES (?, ?, ?, ?)",
            (kind, title[:200], message[:2000], priority),
        )
        self.db.execute(
            "DELETE FROM notify_queue WHERE id NOT IN (SELECT id FROM notify_queue ORDER BY id DESC LIMIT ?)",
            (MAX_QUEUED,),
        )

    def items(self) -> list[dict]:
        return [dict(r) for r in self.db.query("SELECT * FROM notify_queue ORDER BY id")]

    def count(self) -> int:
        row = self.db.one("SELECT COUNT(*) AS n FROM notify_queue")
        return row["n"] if row else 0

    def remove(self, up_to_id: int) -> None:
        self.db.execute("DELETE FROM notify_queue WHERE id <= ?", (up_to_id,))


def digest_text(items: list[dict], period: str) -> tuple[str, str, str]:
    """(title, message, priority) for one digest of held alerts, grouped by kind."""
    n = len(items)
    title = f"GameManager: {n} update{'s' if n != 1 else ''} {period}"
    order = [k for k, _, _, _ in KINDS]
    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it.get("kind") or "other", []).append(it)
    lines: list[str] = []
    for kind in sorted(groups, key=lambda k: order.index(k) if k in order else 99):
        lines.append(f"{KIND_HEADINGS.get(kind, 'Other')}:")
        for it in groups[kind]:
            first = (it.get("message") or "").strip().splitlines()
            detail = f": {first[0]}" if first and kind != "synced" else ""
            lines.append(f"- {it['title']}{detail}")
    body = ""
    for i, line in enumerate(lines):
        if len(body) + len(line) + 40 > DIGEST_CHARS:
            body += f"...and {len(lines) - i} more lines. Open GameManager for the rest."
            break
        body += line + "\n"
    rank = max((PRIORITIES.get(it.get("priority") or "default", 3) for it in items), default=3)
    priority = "high" if rank >= 4 else "default"
    return title, body.strip(), priority


class NotifyError(Exception):
    """Sending failed. The message is safe to show (no address, topic or token)."""


class Notifier:
    def __init__(
        self,
        config: Config,
        client_factory: Callable[[], httpx.Client] | None = None,
        choices: Callable[[], dict[str, Any] | None] | None = None,
        queue: DigestQueue | None = None,
        setting: Callable[[str], Any] | None = None,
    ):
        self.config = config
        self._client_factory = client_factory or (lambda: httpx.Client(timeout=10.0))
        self._choices = choices
        self.queue = queue
        self._setting = setting

    def option(self, key: str) -> Any:
        """A digest setting, or its default."""
        value = None
        if self._setting is not None:
            try:
                value = self._setting(key)
            except Exception:
                log.exception("Could not read a notification setting")
        return DIGEST_DEFAULTS.get(key) if value is None else value

    @property
    def digest_mode(self) -> str:
        mode = str(self.option(DIGEST_SETTING) or "instant")
        return mode if mode in DIGEST_MODE_IDS and self.queue is not None else "instant"

    @property
    def configured(self) -> bool:
        return self.config.has(URL_KEY) and self.config.has(TOPIC_KEY)

    def wants(self, kind: str | None) -> bool:
        if kind is None or self._choices is None:
            return True
        try:
            chosen = self._choices() or {}
        except Exception:  # never lose an alert to a settings read
            log.exception("Could not read the notification choices")
            return True
        default = next((d for k, _, _, d in KINDS if k == kind), True)
        return bool(chosen.get(kind, default))

    def send(
        self,
        title: str,
        message: str,
        *,
        kind: str | None = None,
        priority: str = "default",
        tags: list[str] | None = None,
        click: str | None = None,
    ) -> bool:
        """Send unless it isn't set up or this kind is switched off. Never raises:
        an alert that can't be sent is logged (without the address) and dropped.
        In digest mode it is held for the next digest instead, unless it is urgent
        and urgent alerts are set to go straight away."""
        if not self.configured or not self.wants(kind):
            return False
        if self.digest_mode != "instant" and not (is_urgent(kind, priority) and self.option(URGENT_SETTING)):
            try:
                self.queue.add(kind, title, message, priority)  # type: ignore[union-attr]
                return True
            except Exception:
                log.exception("Could not hold the notification for the digest; sending it now")
        try:
            self.send_now(title, message, priority=priority, tags=tags, click=click)
            return True
        except NotifyError as exc:
            log.warning("Notification not sent: %s", exc)
            return False
        except Exception:
            log.exception("Notification not sent")
            return False

    def send_now(
        self,
        title: str,
        message: str,
        *,
        priority: str = "default",
        tags: list[str] | None = None,
        click: str | None = None,
    ) -> None:
        """Send one message, raising NotifyError with a reason to show if it fails."""
        url = self.config.secret(URL_KEY)
        topic = self.config.secret(TOPIC_KEY)
        if not url or not topic:
            raise NotifyError("Enter the server address and topic first.")
        parts = urlsplit(url if "://" in url else "https://" + url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise NotifyError("The server address must start with http:// or https://.")
        target = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}/{quote(topic, safe='')}"
        headers = {
            # Header values are sent as ASCII; ntfy reads RFC 2047 for anything else (£, €, ›).
            "Title": _header(title),
            "Priority": str(PRIORITIES.get(priority, 3)),
            "Content-Type": "text/plain; charset=utf-8",
        }
        if tags:
            headers["Tags"] = ",".join(tags)
        if click:
            headers["Click"] = click
        token = self.config.secret(TOKEN_KEY)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            with self._client_factory() as client:
                resp = client.post(
                    target, content=message.encode("utf-8"), headers=headers, follow_redirects=False
                )
        except httpx.HTTPError as exc:
            raise NotifyError(f"The ntfy server can't be reached ({type(exc).__name__}).") from None
        if resp.status_code in (401, 403):
            raise NotifyError(
                f"The ntfy server refused the message (HTTP {resp.status_code}): check the access token "
                "and that it may write to this topic."
            )
        if resp.status_code == 429:
            raise NotifyError("The ntfy server is limiting messages (HTTP 429). Try again later.")
        if not 200 <= resp.status_code < 300:
            raise NotifyError(f"The ntfy server answered HTTP {resp.status_code}.")

    def send_digest(self, period: str, click: str | None = None) -> int:
        """Send everything held as one message and forget it. Returns how many
        alerts it held (0: nothing to send). Raises NotifyError if sending fails;
        the alerts are kept for the next try."""
        if self.queue is None:
            return 0
        items = self.queue.items()
        if not items:
            return 0
        title, message, priority = digest_text(items, period)
        self.send_now(title, message, priority=priority, tags=["incoming_envelope"], click=click)
        self.queue.remove(items[-1]["id"])
        return len(items)


def _header(value: str) -> str:
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="
