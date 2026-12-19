"""Downloading a picture, from the internet only.

The addresses come from store and IGDB answers, so they are checked before
GameManager fetches them: every address (and every redirect) must point at a
public host, never at something on the home network such as a router's admin
page. Ported from RetroManager's ``backend/net_guard.py``.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

import httpx

MAX_REDIRECTS = 5
MAX_BYTES = 15 * 1024 * 1024  # a picture bigger than this is not a cover
USER_AGENT = "GameManager (self-hosted game library)"

Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """A picture could not be downloaded. The message is safe to show."""

    def __init__(self, message: str, *, missing: bool = False, limited: bool = False):
        super().__init__(message)
        self.missing = missing  # the source has no such file (404)
        self.limited = limited  # the source is rate limiting (429)


def system_resolver(host: str, port: int) -> list[str]:
    return [a[4][0] for a in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]


def check_public(url: str, resolver: Resolver = system_resolver) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("not a web address")
    try:
        addresses = resolver(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except (OSError, UnicodeError):
        raise FetchError(f"{parts.hostname} could not be found") from None
    if not addresses:
        raise FetchError(f"{parts.hostname} could not be found")
    for address in addresses:
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            raise FetchError(f"{parts.hostname} is on the home network, not the internet")


def sniff(data: bytes) -> str | None:
    """The picture's type from its first bytes, or None if it isn't one."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "avif"
    return None


def download(
    client: httpx.Client, url: str, *, resolver: Resolver = system_resolver, max_bytes: int = MAX_BYTES
) -> bytes:
    """Return the picture at ``url``. Raises FetchError."""
    if url.startswith("//"):
        url = "https:" + url
    for _ in range(MAX_REDIRECTS + 1):
        check_public(url, resolver)
        try:
            with client.stream(
                "GET", url, headers={"User-Agent": USER_AGENT}, follow_redirects=False
            ) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers.get("location", ""))
                    continue
                if resp.status_code in (404, 410):
                    raise FetchError("the source has no such picture", missing=True)
                if resp.status_code == 429:
                    raise FetchError("the source is limiting requests", limited=True)
                if resp.status_code != 200:
                    raise FetchError(f"the source answered HTTP {resp.status_code}")
                length = resp.headers.get("content-length", "")
                if length.isdigit() and int(length) > max_bytes:
                    raise FetchError("the picture is too large")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise FetchError("the picture is too large")
        except httpx.HTTPError as exc:
            raise FetchError(f"could not reach the source ({type(exc).__name__})") from None
        if not sniff(bytes(body[:16])):
            raise FetchError("the source didn't send a picture")
        return bytes(body)
    raise FetchError("too many redirects")
