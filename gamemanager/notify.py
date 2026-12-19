"""Alerts through an ntfy server (https://ntfy.sh, or your own).

The same approach as the Ops hub: a plain POST of the message to
``<server>/<topic>``, with the title, priority and tags as headers and, when
the server needs one, ``Authorization: Bearer <token>``. Redirects are not
followed, so the token never goes anywhere but the server entered.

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


class NotifyError(Exception):
    """Sending failed. The message is safe to show (no address, topic or token)."""


class Notifier:
    def __init__(
        self,
        config: Config,
        client_factory: Callable[[], httpx.Client] | None = None,
        choices: Callable[[], dict[str, Any] | None] | None = None,
    ):
        self.config = config
        self._client_factory = client_factory or (lambda: httpx.Client(timeout=10.0))
        self._choices = choices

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
        an alert that can't be sent is logged (without the address) and dropped."""
        if not self.configured or not self.wants(kind):
            return False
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


def _header(value: str) -> str:
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="
