"""IGDB metadata: covers, descriptions, release dates, genres, developers,
ratings, similar games and DLC lists.

Needs IGDB_CLIENT_ID and IGDB_CLIENT_SECRET (a Twitch developer application)
entered in Settings (or the server env file), and the "Metadata" toggle switched on in Settings.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from ..config import Config
from ..importers.base import Credential, ImporterError
from ..matching import best_title_match

TOKEN_URL = "https://id.twitch.tv/oauth2/token"  # noqa: S105 - a URL, not a secret
GAMES_URL = "https://api.igdb.com/v4/games"
IMAGE_URL = "https://images.igdb.com/igdb/image/upload/{size}/{image_id}.jpg"
COVER_URL = IMAGE_URL.replace("{size}", "t_cover_big")
FIELDS = (
    "name,first_release_date,summary,cover.image_id,genres.name,"
    "involved_companies.developer,involved_companies.company.name,dlcs.name,expansions.name,"
    "artworks.image_id,screenshots.image_id,total_rating,total_rating_count,similar_games.name"
)
MAX_SIMILAR = 10
# Bumped when FIELDS gains something games fetched before should get too.
META_VERSION = 2
MAX_SCREENSHOTS = 4

CREDENTIALS = (
    Credential("Client ID", "IGDB_CLIENT_ID", hint="From a Twitch developer application (dev.twitch.tv)"),
    Credential("Client secret", "IGDB_CLIENT_SECRET"),
)


@dataclass
class Metadata:
    igdb_id: int
    year: int | None
    genre: str | None
    developer: str | None
    description: str | None
    cover_url: str | None
    dlc: list[tuple[str, str]] = field(default_factory=list)
    # Pictures for the server's cache, {kind: url}; used where the stores have none
    images: dict[str, str] = field(default_factory=dict)
    release_date: str | None = None  # "YYYY-MM-DD", first release anywhere
    genres: list[str] = field(default_factory=list)
    rating: float | None = None  # IGDB's total rating, 0 to 100 (critics and players)
    rating_count: int | None = None
    similar: list[tuple[int, str]] = field(default_factory=list)  # (IGDB id, name)


class IGDBClient:
    def __init__(self, config: Config, client: httpx.Client | Callable[[], httpx.Client] | None = None):
        self.config = config
        # Made only when needed (see importers.base.Importer.client)
        self._http = client if isinstance(client, httpx.Client) else None
        self._make_http = client if callable(client) and self._http is None else None
        self._token: str | None = None
        self._token_expires = 0.0

    @property
    def client(self) -> httpx.Client:
        if self._http is None:
            self._http = (self._make_http or (lambda: httpx.Client(timeout=30.0)))()
        return self._http

    @client.setter
    def client(self, value: httpx.Client) -> None:
        self._http = value

    def is_configured(self) -> bool:
        return all(self.config.has(c.env) for c in CREDENTIALS)

    def _auth(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        try:
            resp = self.client.post(
                TOKEN_URL,
                params={
                    "client_id": self.config.secret("IGDB_CLIENT_ID"),
                    "client_secret": self.config.secret("IGDB_CLIENT_SECRET"),
                    "grant_type": "client_credentials",
                },
            )
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach Twitch: {type(exc).__name__}") from None
        if resp.status_code in (400, 401, 403):
            raise ImporterError("Twitch rejected the IGDB client ID or secret.", auth=True)
        if resp.status_code >= 400:
            raise ImporterError(f"Twitch answered HTTP {resp.status_code}.")
        body = resp.json()
        self._token = body["access_token"]
        self._token_expires = time.time() + float(body.get("expires_in", 3600))
        return self._token

    def _query(self, query: str) -> list[dict]:
        token = self._auth()
        try:
            resp = self.client.post(
                GAMES_URL,
                content=query,
                headers={
                    "Client-ID": self.config.secret("IGDB_CLIENT_ID"),
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
            )
        except httpx.HTTPError as exc:
            raise ImporterError(f"Could not reach IGDB: {type(exc).__name__}") from None
        if resp.status_code in (401, 403):
            self._token = None
            raise ImporterError("IGDB rejected the access token.", auth=True)
        if resp.status_code == 429:
            time.sleep(1)
            return []
        if resp.status_code >= 400:
            raise ImporterError(f"IGDB answered HTTP {resp.status_code}.")
        try:
            body = resp.json()
        except ValueError:
            raise ImporterError("IGDB sent an answer that isn't JSON.") from None
        return [r for r in body if isinstance(r, dict) and "id" in r] if isinstance(body, list) else []

    def search(self, title: str) -> list[dict]:
        safe = title.replace("\\", " ").replace('"', " ")
        return self._query(f'search "{safe}"; fields {FIELDS}; where version_parent = null; limit 8;')

    def game(self, igdb_id: int) -> Metadata | None:
        """One game by its IGDB id (a match picked by hand)."""
        found = self._query(f"fields {FIELDS}; where id = {int(igdb_id)};")
        return to_metadata(found[0]) if found else None

    def lookup(self, title: str) -> Metadata | None:
        results = self.search(title)
        return best_match(title, results)

    def test(self) -> str:
        self._auth()
        return "Connection works."


def best_match(title: str, results: list[dict]) -> Metadata | None:
    best = best_title_match(title, results)
    return to_metadata(best) if best is not None else None


def _image_ids(value) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [i["image_id"] for i in items if isinstance(i, dict) and isinstance(i.get("image_id"), str)]


def to_metadata(r: dict) -> Metadata:
    year = release_date = None
    if r.get("first_release_date"):
        try:
            when = datetime.fromtimestamp(int(r["first_release_date"]), tz=UTC)
            year, release_date = when.year, when.strftime("%Y-%m-%d")
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    rating = r.get("total_rating")
    rating = round(float(rating), 1) if isinstance(rating, int | float) and 0 <= rating <= 100 else None
    count = r.get("total_rating_count")
    similar = [
        (int(x["id"]), str(x["name"]))
        for x in (r.get("similar_games") or [])
        if isinstance(x, dict) and isinstance(x.get("id"), int) and x.get("name")
    ][:MAX_SIMILAR]
    genres = [g.get("name") for g in r.get("genres", []) if g.get("name")]
    devs = [
        ic.get("company", {}).get("name") for ic in r.get("involved_companies", []) if ic.get("developer")
    ]
    cover = r.get("cover", {}).get("image_id") if isinstance(r.get("cover"), dict) else None
    dlc = [(d["name"], "DLC") for d in r.get("dlcs", []) if d.get("name")]
    dlc += [(d["name"], "Expansion") for d in r.get("expansions", []) if d.get("name")]
    images: dict[str, str] = {}
    if cover:
        images["cover"] = IMAGE_URL.format(size="t_cover_big_2x", image_id=cover)
    artworks = _image_ids(r.get("artworks"))
    if artworks:
        images["hero"] = IMAGE_URL.format(size="t_1080p", image_id=artworks[0])
    for i, shot in enumerate(_image_ids(r.get("screenshots"))[:MAX_SCREENSHOTS], start=1):
        images[f"screenshot_{i}"] = IMAGE_URL.format(size="t_screenshot_big", image_id=shot)
    return Metadata(
        igdb_id=int(r["id"]),
        year=year,
        genre=genres[0] if genres else None,
        developer=next((d for d in devs if d), None),
        description=r.get("summary"),
        cover_url=COVER_URL.format(image_id=cover) if cover else None,
        dlc=dlc,
        images=images,
        release_date=release_date,
        genres=genres,
        rating=rating,
        rating_count=int(count) if isinstance(count, int) and rating is not None else None,
        similar=similar,
    )
