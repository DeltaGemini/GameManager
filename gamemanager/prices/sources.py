"""Where prices come from. Each source turns one store's public answer into Offers.

No source needs an account. Steam, GOG, Nintendo and Xbox are the stores' own
public store addresses (unofficial for GOG, Nintendo and Xbox, so they may
change). CheapShark is a free price comparison site (US dollars only) and
IsThereAnyDeal needs a free API key typed into Settings > Prices. PlayStation
and the Epic store have no address that works from a server without signing in,
so they get a search link instead.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from ..matching import loose_key
from .regions import Region

USER_AGENT = "GameManager (self-hosted game library; price check on request)"
TIMEOUT = 12.0

STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"
STEAM_DETAILS = "https://store.steampowered.com/api/appdetails"
GOG_CATALOG = "https://catalog.gog.com/v1/catalog"
NINTENDO_SEARCH = "https://searching.nintendo-europe.com/{index}/select"
XBOX_SEARCH = "https://displaycatalog.mp.microsoft.com/v7.0/productFamilies/autosuggest"
XBOX_PRODUCTS = "https://displaycatalog.mp.microsoft.com/v7.0/products"
CHEAPSHARK = "https://www.cheapshark.com/api/1.0"
ITAD = "https://api.isthereanydeal.com"

ITAD_KEY = "ITAD_API_KEY"


class SourceError(Exception):
    """A store could not be asked. The message is shown next to that store."""

    def __init__(self, message: str, *, auth: bool = False):
        super().__init__(message)
        self.auth = auth


@dataclass
class Offer:
    store: str  # steam, gog, nintendo, xbox, or a shop named by an aggregator
    store_label: str
    title: str  # the store's own name for the game
    price: float | None  # what it costs now; 0 = free; None = no price shown
    regular: float | None
    currency: str
    url: str
    cut: int = 0  # percent off
    platform: str = "PC"
    via: str = ""  # CheapShark or IsThereAnyDeal when a comparison site found it

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Low:
    """The lowest price a comparison site has seen."""

    title: str
    price: float
    currency: str
    via: str
    shop: str = ""
    when: str = ""


@dataclass
class Found:
    offers: list[Offer] = field(default_factory=list)
    lows: list[Low] = field(default_factory=list)


def _get(client: httpx.Client, url: str, params: dict | None = None, *, name: str, headers=None) -> Any:
    try:
        resp = client.get(
            url, params=params, headers={"User-Agent": USER_AGENT, **(headers or {})}, timeout=TIMEOUT
        )
    except httpx.HTTPError as exc:
        raise SourceError(f"Could not reach {name} ({type(exc).__name__}).") from None
    return _body(resp, name)


def _body(resp: httpx.Response, name: str) -> Any:
    if resp.status_code in (401, 403):
        raise SourceError(f"{name} refused the request (HTTP {resp.status_code}).", auth=True)
    if resp.status_code == 429:
        raise SourceError(f"{name} asked us to slow down. Try again in a few minutes.")
    if resp.status_code >= 400:
        raise SourceError(f"{name} answered HTTP {resp.status_code}.")
    try:
        return resp.json()
    except ValueError:
        raise SourceError(f"{name} sent an answer that isn't JSON.") from None


def _num(value: Any) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _cut(price: float | None, regular: float | None) -> int:
    if price is None or not regular or price >= regular:
        return 0
    return round((1 - price / regular) * 100)


# ------------------------------------------------------------------ Steam
def steam_url(appid: Any) -> str:
    return f"https://store.steampowered.com/app/{appid}/"


def steam_search(client: httpx.Client, query: str, region: Region) -> Found:
    body = _get(client, STEAM_SEARCH, {"term": query, "cc": region.code, "l": "english"}, name="Steam")
    offers = []
    for item in (body or {}).get("items") or []:
        if not isinstance(item, dict) or item.get("type") != "app" or not item.get("name"):
            continue
        price = item.get("price") if isinstance(item.get("price"), dict) else None
        # Steam gives prices in pence/cents. No price block: free, or not for sale.
        now = _num(price["final"]) / 100 if price and _num(price.get("final")) is not None else None
        was = _num(price["initial"]) / 100 if price and _num(price.get("initial")) is not None else None
        offers.append(
            Offer(
                store="steam",
                store_label="Steam",
                title=item["name"],
                price=now,
                regular=was,
                currency=(price or {}).get("currency") or region.currency,
                url=steam_url(item.get("id")),
                cut=_cut(now, was),
            )
        )
    return Found(offers)


def steam_app(client: httpx.Client, appid: str, title: str, region: Region) -> Found:
    """One app by its id, for a game already on the Steam wishlist."""
    body = _get(
        client,
        STEAM_DETAILS,
        {"appids": appid, "cc": region.code, "filters": "basic,price_overview"},
        name="Steam",
    )
    entry = (body or {}).get(str(appid)) or {}
    data = entry.get("data") if entry.get("success") else None
    if not isinstance(data, dict):
        return Found()
    po = data.get("price_overview") if isinstance(data.get("price_overview"), dict) else None
    if po:
        now, was = (_num(po.get("final")) or 0) / 100, (_num(po.get("initial")) or 0) / 100
        currency = po.get("currency") or region.currency
    else:
        now = 0.0 if data.get("is_free") else None
        was, currency = None, region.currency
    return Found(
        [
            Offer(
                store="steam",
                store_label="Steam",
                title=data.get("name") or title,
                price=now,
                regular=was,
                currency=currency,
                url=steam_url(appid),
                cut=_cut(now, was),
            )
        ]
    )


# -------------------------------------------------------------------- GOG
def gog_search(client: httpx.Client, query: str, region: Region) -> Found:
    params = {
        "query": f"like:{query}",
        "limit": "8",
        "countryCode": region.code,
        "currencyCode": region.currency,
        "productType": "in:game,pack",
        "locale": "en-US",
    }
    body = _get(client, GOG_CATALOG, params, name="GOG")
    offers = []
    for p in (body or {}).get("products") or []:
        if not isinstance(p, dict) or not p.get("title"):
            continue
        price = p.get("price") if isinstance(p.get("price"), dict) else {}
        final = price.get("finalMoney") if isinstance(price.get("finalMoney"), dict) else {}
        base = price.get("baseMoney") if isinstance(price.get("baseMoney"), dict) else {}
        now, was = _num(final.get("amount")), _num(base.get("amount"))
        link = p.get("storeLink") if str(p.get("storeLink", "")).startswith("https://www.gog.com/") else None
        offers.append(
            Offer(
                store="gog",
                store_label="GOG",
                title=p["title"],
                price=now,
                regular=was,
                currency=final.get("currency") or region.currency,
                url=link or f"https://www.gog.com/en/game/{quote(str(p.get('slug') or ''))}",
                cut=_cut(now, was),
            )
        )
    return Found(offers)


# --------------------------------------------------------------- Nintendo
NINTENDO_FILTER = "type:GAME AND system_type:nintendoswitch*"


def nintendo_search(client: httpx.Client, query: str, region: Region) -> Found:
    if not region.nintendo:
        return Found()
    params = {"q": query, "fq": NINTENDO_FILTER, "rows": "8", "wt": "json"}
    body = _get(client, NINTENDO_SEARCH.format(index=region.nintendo), params, name="Nintendo")
    docs = ((body or {}).get("response") or {}).get("docs") or []
    offers = []
    for d in docs:
        if not isinstance(d, dict) or not isinstance(d.get("title"), str):
            continue
        was = _num(d.get("price_regular_f"))
        now = _num(d.get("price_lowest_f"))
        if now is None:
            now = was
        if was is not None and was < 0:  # Nintendo uses negative numbers for "no price"
            now = was = None
        path = d.get("url") if isinstance(d.get("url"), str) and d["url"].startswith("/") else ""
        offers.append(
            Offer(
                store="nintendo",
                store_label="Nintendo eShop",
                title=d["title"],
                price=now,
                regular=was,
                currency=region.currency,
                url=f"https://www.nintendo.com{path}"
                if path
                else f"https://www.nintendo.com/{region.locale}/Search/Search-299117.html?q={quote(query)}",
                cut=_cut(now, was),
                platform="Switch",
            )
        )
    return Found(offers)


# ------------------------------------------------------------------- Xbox
def _xbox_lang(region: Region) -> str:
    lang, _, country = region.locale.partition("-")
    return f"{lang}-{country.upper()}"


def xbox_search(client: httpx.Client, query: str, region: Region) -> Found:
    lang = _xbox_lang(region)
    params = {
        "market": region.code,
        "languages": lang,
        "query": query,
        "productFamilyNames": "Games",
        "topProducts": "6",
    }
    ids = _xbox_ids(_get(client, XBOX_SEARCH, params, name="Xbox"))
    if not ids and not query.lower().startswith("the "):
        # Xbox's search matches the start of a title: "witcher 3" finds nothing,
        # "the witcher 3" finds The Witcher 3.
        params["query"] = "the " + query
        ids = _xbox_ids(_get(client, XBOX_SEARCH, params, name="Xbox"))
    if not ids:
        return Found()
    params = {"bigIds": ",".join(ids[:6]), "market": region.code, "languages": lang, "actionFilter": "Browse"}
    body = _get(client, XBOX_PRODUCTS, params, name="Xbox")
    offers = []
    for p in (body or {}).get("Products") or []:
        offer = _xbox_offer(p, region)
        if offer:
            offers.append(offer)
    return Found(offers)


def _xbox_ids(body: Any) -> list[str]:
    ids = []
    for family in (body or {}).get("Results") or [] if isinstance(body, dict) else []:
        if not isinstance(family, dict) or family.get("ProductFamilyName") != "Games":
            continue
        for p in family.get("Products") or []:
            if isinstance(p, dict) and isinstance(p.get("ProductId"), str) and p["ProductId"].isalnum():
                ids.append(p["ProductId"])
    return ids


def _xbox_offer(p: Any, region: Region) -> Offer | None:
    if not isinstance(p, dict) or not isinstance(p.get("ProductId"), str):
        return None
    if p.get("ProductType") not in (None, "Game"):
        return None  # DLC ("Durable"), language packs and add-ons
    names = [x.get("ProductTitle") for x in p.get("LocalizedProperties") or [] if isinstance(x, dict)]
    title = next((n for n in names if isinstance(n, str) and n), None)
    if not title:
        return None
    best: tuple[float, float, str] | None = None
    for sku in p.get("DisplaySkuAvailabilities") or []:
        for av in (sku or {}).get("Availabilities") or []:
            if not isinstance(av, dict) or "Purchase" not in (av.get("Actions") or []):
                continue
            price = ((av.get("OrderManagementData") or {}).get("Price")) or {}
            now, was = _num(price.get("ListPrice")), _num(price.get("MSRP"))
            if now is None:
                continue
            if best is None or now < best[0]:
                best = (now, was if was is not None else now, price.get("CurrencyCode") or region.currency)
    pid = p["ProductId"]
    url = f"https://www.xbox.com/{_xbox_lang(region)}/games/store/game/{quote(pid)}"
    if best is None:
        return Offer("xbox", "Xbox Store", title, None, None, region.currency, url, platform="Xbox")
    return Offer("xbox", "Xbox Store", title, best[0], best[1], best[2], url, _cut(best[0], best[1]), "Xbox")


# -------------------------------------------------------------- CheapShark
# Store names, in case /stores can't be read. CheapShark's store ids.
CHEAPSHARK_STORES = {
    "1": "Steam",
    "2": "GamersGate",
    "3": "GreenManGaming",
    "7": "GOG",
    "8": "EA app",
    "11": "Humble Store",
    "13": "Ubisoft Store",
    "15": "Fanatical",
    "21": "WinGameStore",
    "23": "GameBillet",
    "24": "Voidu",
    "25": "Epic Games Store",
    "27": "Gamesplanet",
    "28": "Gamesload",
    "29": "2Game",
    "30": "IndieGala",
    "31": "Blizzard Shop",
    "33": "DLGamer",
    "34": "Noctre",
    "35": "DreamGame",
}
CHEAPSHARK_DIRECT = {"1": "steam", "7": "gog"}  # stores asked directly, in the home currency


def cheapshark_search(client: httpx.Client, query: str, wanted) -> Found:
    """Up to three of CheapShark's games whose names ``wanted(name)`` accepts, with their deals."""
    games = _get(client, f"{CHEAPSHARK}/games", {"title": query, "limit": "12"}, name="CheapShark")
    picked = [
        g
        for g in games or []
        if isinstance(g, dict) and str(g.get("gameID", "")).isdigit() and wanted(str(g.get("external") or ""))
    ][:3]
    if not picked:
        return Found()
    ids = ",".join(str(g["gameID"]) for g in picked)
    body = _get(client, f"{CHEAPSHARK}/games", {"ids": ids}, name="CheapShark")
    found = Found()
    for info in body.values() if isinstance(body, dict) else []:
        if not isinstance(info, dict):
            continue
        title = str((info.get("info") or {}).get("title") or "")
        if not title:
            continue
        low = info.get("cheapestPriceEver") or {}
        if _num(low.get("price")) is not None:
            when = ""
            if str(low.get("date", "")).isdigit():
                when = datetime.fromtimestamp(int(low["date"]), tz=UTC).strftime("%Y-%m-%d")
            found.lows.append(Low(title, _num(low["price"]) or 0.0, "USD", "CheapShark", when=when))
        for d in info.get("deals") or []:
            if not isinstance(d, dict) or not d.get("dealID"):
                continue
            sid = str(d.get("storeID"))
            now, was = _num(d.get("price")), _num(d.get("retailPrice"))
            found.offers.append(
                Offer(
                    store=CHEAPSHARK_DIRECT.get(sid, f"cs{sid}"),
                    store_label=CHEAPSHARK_STORES.get(sid, f"Store {sid}"),
                    title=title,
                    price=now,
                    regular=was,
                    currency="USD",
                    url=f"https://www.cheapshark.com/redirect?dealID={quote(str(d['dealID']))}",
                    cut=_cut(now, was),
                    via="CheapShark",
                )
            )
    return found


# ---------------------------------------------------------- IsThereAnyDeal
ITAD_DIRECT = {"steam": "steam", "gog": "gog"}


def _itad_shop_key(name: str) -> str:
    key = loose_key(name).replace(" ", "")
    return ITAD_DIRECT.get(key, f"itad-{key}")


def itad_search(client: httpx.Client, query: str, region: Region, key: str, wanted) -> Found:
    params = {"title": query, "results": "10", "key": key}
    games = _get(client, f"{ITAD}/games/search/v1", params, name="IsThereAnyDeal")
    picked = [
        g
        for g in games or []
        if isinstance(g, dict)
        and isinstance(g.get("id"), str)
        and g.get("type") in (None, "game")
        and wanted(str(g.get("title") or ""))
    ][:3]
    if not picked:
        return Found()
    titles = {g["id"]: str(g["title"]) for g in picked}
    slugs = {g["id"]: str(g.get("slug") or "") for g in picked}
    try:
        resp = client.post(
            f"{ITAD}/games/prices/v3",
            params={"key": key, "country": region.code, "deals": "false", "vouchers": "false"},
            json=list(titles),
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as exc:
        raise SourceError(f"Could not reach IsThereAnyDeal ({type(exc).__name__}).") from None
    body = _body(resp, "IsThereAnyDeal")
    found = Found()
    for g in body or []:
        if not isinstance(g, dict) or g.get("id") not in titles:
            continue
        title = titles[g["id"]]
        page = f"https://isthereanydeal.com/game/{quote(slugs[g['id']])}/info/"
        low = ((g.get("historyLow") or {}).get("all")) or {}
        if _num(low.get("amount")) is not None:
            found.lows.append(
                Low(
                    title,
                    _num(low["amount"]) or 0.0,
                    low.get("currency") or region.currency,
                    "IsThereAnyDeal",
                )
            )
        for d in g.get("deals") or []:
            if not isinstance(d, dict):
                continue
            shop = str((d.get("shop") or {}).get("name") or "")
            price, regular = d.get("price") or {}, d.get("regular") or {}
            now, was = _num(price.get("amount")), _num(regular.get("amount"))
            url = d.get("url") if str(d.get("url", "")).startswith("https://") else page
            found.offers.append(
                Offer(
                    store=_itad_shop_key(shop),
                    store_label=shop or "Shop",
                    title=title,
                    price=now,
                    regular=was,
                    currency=price.get("currency") or region.currency,
                    url=url,
                    cut=int(d.get("cut") or _cut(now, was)),
                    via="IsThereAnyDeal",
                )
            )
    return found


def itad_test(client: httpx.Client, key: str) -> str:
    _get(
        client,
        f"{ITAD}/games/search/v1",
        {"title": "portal", "results": "1", "key": key},
        name="IsThereAnyDeal",
    )
    return "IsThereAnyDeal accepted the key."


# ----------------------------------------------------------- search links
def search_links(query: str, region: Region) -> list[dict]:
    """Stores with no price address that works from a server: a link to their own search."""
    q = quote(query)
    return [
        {
            "key": "psn",
            "label": "PlayStation Store",
            "url": f"https://store.playstation.com/{region.locale}/search/{q}",
        },
        {
            "key": "epic",
            "label": "Epic Games Store",
            "url": f"https://store.epicgames.com/{region.locale}/browse?q={q}",
        },
    ]
