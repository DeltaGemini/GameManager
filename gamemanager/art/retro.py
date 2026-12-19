"""RetroManager's own pictures for retro games.

RetroManager has already scraped box art, fan art, wheels and screenshots for
each ROM, so GameManager takes those rather than looking the games up again.
RetroManager runs on the home network, which the internet-only download guard
refuses on purpose, so these are fetched by this module instead: only from the
RetroManager address entered in Settings, only under its ``/api/media/`` path,
signed in as the profile entered there, and never following a redirect.
"""

from __future__ import annotations

from urllib.parse import quote

import httpx

from ..config import Config
from ..importers.base import ImporterError
from ..importers.retromanager import RetroManagerImporter, base_address
from .fetch import MAX_BYTES, USER_AGENT, FetchError, sniff
from .sources import RETRO_PREFIX, safe_media_path


class RetroMedia:
    """Downloads ``rm:`` pictures. Uses its own HTTP client, so RetroManager's
    sign-in cookie is never sent to any other host."""

    def __init__(self, config: Config, client: httpx.Client):
        self.client = client
        self.importer = RetroManagerImporter(config, client)
        self.base = base_address(config.secret("RETROMANAGER_URL"))
        self._signed_in = False

    def get(self, value: str, max_bytes: int = MAX_BYTES) -> bytes:
        path = safe_media_path(value.removeprefix(RETRO_PREFIX)) if value.startswith(RETRO_PREFIX) else None
        if not path:
            raise FetchError("not a RetroManager picture", missing=True)
        if not self.base:
            # No address in Settings: skip RetroManager for the rest of the run.
            raise FetchError("no RetroManager address in Settings", limited=True)
        if not self._signed_in:
            try:
                self.importer._sign_in(self.base)
            except ImporterError as exc:
                raise FetchError(str(exc), limited=True) from None
            self._signed_in = True
        url = f"{self.base}/api/media/{quote(path, safe='/')}"
        try:
            with self.client.stream(
                "GET", url, headers={"User-Agent": USER_AGENT}, follow_redirects=False
            ) as resp:
                if resp.status_code in (401, 403):
                    raise FetchError("RetroManager refused the picture for this profile", limited=True)
                if resp.status_code in (404, 410):
                    raise FetchError("RetroManager has no such picture", missing=True)
                if resp.status_code != 200:
                    raise FetchError(f"RetroManager answered HTTP {resp.status_code}")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise FetchError("the picture is too large")
        except httpx.HTTPError as exc:
            raise FetchError(f"could not reach RetroManager ({type(exc).__name__})", limited=True) from None
        if not sniff(bytes(body[:16])):
            raise FetchError("RetroManager didn't send a picture")
        return bytes(body)
