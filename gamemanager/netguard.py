"""Home-network-only guard and basic cross-site request protection.

GameManager has no login. It is meant to be reachable only from the home
network, so every request from an address outside GM_ALLOWED_NETWORKS is
refused, and form posts must come from a GameManager page.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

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


def same_origin(request: Request) -> bool:
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True  # non-browser clients; the network guard still applies
    if origin == "null":
        return False
    return urlsplit(origin).netloc == request.headers.get("host", "")


class HomeNetworkMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, networks):
        super().__init__(app)
        self.networks = networks

    async def dispatch(self, request: Request, call_next) -> Response:
        host = request.client.host if request.client else None
        if not client_allowed(host, self.networks):
            return PlainTextResponse("GameManager is only available on the home network.", status_code=403)
        if request.method not in SAFE_METHODS and not same_origin(request):
            return PlainTextResponse("Cross-site request refused.", status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' https://images.igdb.com data:; "
            "style-src 'self'; script-src 'self'; frame-ancestors 'none'; form-action 'self'",
        )
        return response
