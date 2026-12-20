"""Shared plumbing for stores that need a one-time sign-in (Epic, GOG).

The flow works from any browser on the home network, phone or PC:

1. Settings shows a button that opens the store's own sign-in page.
2. After signing in, the store shows a one-time code (Epic) or lands on an
   address with the code in it (GOG). The user copies it.
3. The user pastes it into Settings. The server swaps it for tokens and keeps
   them in the data volume (see ``gamemanager/vault.py``).

From then on the server refreshes the tokens itself on each sync. The code and
the tokens are never shown, logged or written to the library database.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlsplit

import httpx

from ..vault import StorageUnavailable, lock_for, token_vault
from .base import Importer, ImporterError

# An authorisation code is a short run of letters, digits and a few symbols.
_CODE = re.compile(r"^[A-Za-z0-9._~-]{6,512}$")


def extract_code(pasted: str, field: str = "code") -> str | None:
    """Pull the code out of whatever the user pasted: the bare code, the
    address the browser landed on, or the JSON page Epic shows."""
    text = (pasted or "").strip().strip("\"'")
    if not text:
        return None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            for key in dict.fromkeys((field, "authorizationCode", "code")):
                value = data.get(key)
                if isinstance(value, str) and _CODE.match(value.strip()):
                    return value.strip()
            return None
    m = re.search(r'"authorizationCode"\s*:\s*"([^"]+)"', text)
    if m and _CODE.match(m.group(1)):
        return m.group(1)
    if "://" in text or text.startswith(("embed.", "www.")) or "?" in text:
        query = parse_qs(urlsplit(text if "://" in text else "https://" + text).query)
        for key in (field, "code"):
            values = query.get(key)
            if values and _CODE.match(values[0]):
                return values[0]
        return None
    return text if _CODE.match(text) else None


class LoginImporter(Importer):
    """An importer whose credentials come from a sign-in done in Settings."""

    setup = "login"
    # Shown on the Settings page, in order, beside the "open sign-in page" button.
    login_steps: ClassVar[tuple[str, ...]] = ()
    login_button: ClassVar[str] = "Open the sign-in page"
    paste_label: ClassVar[str] = "Paste the code here"
    # Used in messages: "Epic login", "GOG login".
    store_name: ClassVar[str] = ""
    # The JSON key or address parameter the code is pasted under, if not "code".
    code_field: ClassVar[str] = "code"
    # What the pasted thing is called in messages.
    code_name: ClassVar[str] = "code"

    @property
    def vault(self):
        return token_vault(self.config.data_dir)

    # ---------------------------------------------------------------- state
    def is_configured(self) -> bool:
        return self.vault.has(self.key)

    def missing(self) -> list[str]:
        return [] if self.is_configured() else ["a sign-in from Settings"]

    def login_url(self) -> str:
        raise NotImplementedError

    # ---------------------------------------------------------------- login
    def complete_login(self, pasted: str) -> str:
        if not self.vault.available:
            raise ImporterError("GameManager has no data folder to keep the login in (check GM_DB_PATH).")
        code = self.extract(pasted)
        if not code:
            raise ImporterError(
                f"That doesn't look like a {self.store_name} {self.code_name}. Copy the whole "
                f"{self.code_name}, or the whole address or page from the browser, and paste it again.",
                auth=True,
            )
        tokens = self.exchange_code(code)
        try:
            with lock_for(f"token:{self.key}"):
                self.vault.put(self.key, tokens)
        except (OSError, StorageUnavailable):
            raise ImporterError("Signed in, but the login could not be saved in the data folder.") from None
        self.after_login()
        return f"Connected to {self.store_name}. The login is kept on the server only."

    def extract(self, pasted: str) -> str | None:
        """The one-time code in what the user pasted, or None. May raise
        ImporterError with a more specific message."""
        return extract_code(pasted, self.code_field)

    def after_login(self) -> None:
        """Called once the new login is saved."""

    def login_health(self, now: float | None = None) -> dict[str, Any] | None:
        """How long the kept login lasts, for the Sync page. Times only: never a
        token. None when not connected.

        ``state`` is ``renews`` (a refresh token with no end date), ``ok``,
        ``soon`` (under a week left) or ``expired``; ``until`` is when it runs
        out (epoch seconds) or None when it renews itself."""
        now = time.time() if now is None else now
        try:
            tokens = self.vault.get(self.key)
        except (OSError, StorageUnavailable, ValueError):
            return None
        if not tokens or not tokens.get("access_token"):
            return None

        def num(name: str) -> float | None:
            try:
                value = tokens.get(name)
                return float(value) if value else None
            except (TypeError, ValueError):
                return None

        if tokens.get("refresh_token"):
            until = num("refresh_expires_at")
        else:
            until = num("expires_at")  # no refresh token: the access token is all there is
        if until is None:
            state = "renews" if tokens.get("refresh_token") else "ok"
        elif until <= now:
            state = "expired"
        elif until - now < 7 * 86400:
            state = "soon"
        else:
            state = "ok"
        return {"state": state, "until": until, "connected_at": num("connected_at")}

    def disconnect(self) -> bool:
        with lock_for(f"token:{self.key}"):
            return self.vault.delete(self.key)

    # --------------------------------------------------------------- tokens
    def exchange_code(self, code: str) -> dict[str, Any]:
        """Swap a one-time code for tokens. Return a dict with access_token,
        refresh_token, expires_at (epoch seconds) and refresh_expires_at."""
        raise NotImplementedError

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        raise NotImplementedError

    def access_token(self) -> str:
        expired = ImporterError(
            f"The {self.store_name} login has expired or was signed out. "
            "Open Settings and connect again (it takes a minute).",
            auth=True,
        )
        with lock_for(f"token:{self.key}"):
            tokens = self.vault.get(self.key)
            if not tokens or not tokens.get("access_token"):
                raise ImporterError(
                    f"Not connected to {self.store_name} yet. Open Settings and sign in.", auth=True
                )
            if float(tokens.get("expires_at") or 0) > time.time() + 120:
                return str(tokens["access_token"])
            refresh_token = tokens.get("refresh_token")
            refresh_until = tokens.get("refresh_expires_at")
            if not refresh_token or (refresh_until and float(refresh_until) < time.time()):
                raise expired
            new = self.refresh(str(refresh_token))
            try:
                self.vault.put(self.key, {**tokens, **new})
            except OSError:
                pass  # still usable for this sync; the next one refreshes again
            return str(new["access_token"])

    # ------------------------------------------------------------ requests
    def request(self, method: str, url: str, what: str, **kwargs) -> httpx.Response:
        """One HTTP call with value-free error messages. Never raises httpx
        errors, whose text can carry the address (and with it a code)."""
        try:
            resp = self.client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise ImporterError(
                f"Could not reach {self.store_name} for {what}: {type(exc).__name__}"
            ) from None
        if resp.status_code == 429:
            raise ImporterError(f"{self.store_name} is limiting requests. Try again in a few minutes.")
        if resp.status_code >= 500:
            raise ImporterError(
                f"{self.store_name} answered HTTP {resp.status_code} for {what}. "
                "Their service may be down; try again later."
            )
        return resp

    def json_of(self, resp: httpx.Response, what: str) -> Any:
        try:
            return resp.json()
        except ValueError:
            raise ImporterError(
                f"{self.store_name} sent something that is not JSON for {what}. "
                "This unofficial connection may have changed; check for a GameManager update."
            ) from None
