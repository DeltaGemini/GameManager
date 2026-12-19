"""Home-network-only guard and basic cross-site request protection.

GameManager has no login. It is meant to be reachable only from the home
network, so every request from an address outside GM_ALLOWED_NETWORKS is
refused, and form posts must come from a GameManager page.
"""

from __future__ import annotations

import html
import ipaddress
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def client_allowed(host: str | None, networks) -> bool:
    if not host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return host == "testclient"  # Starlette's test client
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in net for net in networks)


DEFAULT_PORTS = {"http": "80", "https": "443"}

CROSS_SITE_MESSAGE = (
    "This request did not come from a GameManager page, so it was refused. "
    "Open GameManager at its own address and try again."
)


def _netloc(value: str, scheme: str = "http") -> str:
    """host:port in lower case, with the default port for the scheme added."""
    value = value.strip().lower()
    if not value:
        return ""
    if value.startswith("[") and "]" in value:  # IPv6 literal
        host, _, rest = value[1:].partition("]")
        port = rest.lstrip(":")
        host = f"[{host}]"
    else:
        host, _, port = value.rpartition(":") if value.count(":") == 1 else (value, "", "")
    return f"{host}:{port or DEFAULT_PORTS.get(scheme, '80')}"


def _origin_netloc(origin: str) -> str:
    parts = urlsplit(origin)
    return _netloc(parts.netloc, parts.scheme or "http") if parts.netloc else ""


def _served_netlocs(request: Request) -> set[str]:
    """Every host:port the browser may have used to reach this server: the
    Host header, and what a reverse proxy in front says it was asked for."""
    scheme = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
    names = {_netloc(request.headers.get("host", ""), request.url.scheme)}
    for header in ("x-forwarded-host", "x-original-host"):
        for value in request.headers.get(header, "").split(","):
            if value.strip():
                names.add(_netloc(value, scheme))
    names.discard("")
    return names


def same_origin(request: Request) -> bool:
    """True when a state-changing request came from one of GameManager's own pages.

    Browsers send Sec-Fetch-Site on every request, and a page cannot forge it,
    so it is trusted first. Older browsers fall back to comparing Origin (or
    Referer) with the address the server was reached on, so any LAN address,
    hostname or port mapping works.
    """
    site = request.headers.get("sec-fetch-site", "").strip().lower()
    if site in ("same-origin", "none"):
        return True
    if site in ("same-site", "cross-site"):
        return False
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True  # non-browser clients; the network guard still applies
    if origin == "null":
        return False
    return _origin_netloc(origin) in _served_netlocs(request)


def refusal(request: Request, message: str) -> Response:
    """A 403 the UI can show: JSON for scripts, a readable page for forms."""
    wants_json = "application/json" in request.headers.get("accept", "") or request.url.path.startswith(
        "/api/"
    )
    if wants_json:
        return JSONResponse({"ok": False, "error": message}, status_code=403)
    body = (
        "<!doctype html><meta charset=utf-8><title>GameManager: request refused</title>"
        f'<h1>Request refused</h1><p>{html.escape(message)}</p><p><a href="/">Back to GameManager</a></p>'
    )
    return HTMLResponse(body, status_code=403)


class HomeNetworkMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, networks):
        super().__init__(app)
        self.networks = networks

    async def dispatch(self, request: Request, call_next) -> Response:
        host = request.client.host if request.client else None
        if not client_allowed(host, self.networks):
            return refusal(request, "GameManager is only available on the home network.")
        if request.method not in SAFE_METHODS and not same_origin(request):
            return refusal(request, CROSS_SITE_MESSAGE)
        response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # Not "no-referrer": with it, browsers send "Origin: null" on every
        # form post, even to the same site, and every post would be refused.
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' https://images.igdb.com data:; "
            "style-src 'self'; script-src 'self'; frame-ancestors 'none'; form-action 'self'",
        )
        return response
