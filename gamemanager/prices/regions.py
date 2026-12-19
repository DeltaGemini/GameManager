"""Countries prices can be shown for, and how each store spells them."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    code: str  # ISO country code: Steam's cc, GOG's countryCode, IsThereAnyDeal's country
    label: str
    currency: str
    locale: str  # xx-yy, for Xbox's market language and the stores' own pages
    nintendo: str | None = None  # the index of Nintendo's European store search, if it covers the country


REGIONS: dict[str, Region] = {
    r.code: r
    for r in (
        Region("GB", "United Kingdom (£)", "GBP", "en-gb", "en"),
        Region("IE", "Ireland (€)", "EUR", "en-ie"),
        Region("DE", "Germany (€)", "EUR", "de-de", "de"),
        Region("FR", "France (€)", "EUR", "fr-fr", "fr"),
        Region("ES", "Spain (€)", "EUR", "es-es", "es"),
        Region("IT", "Italy (€)", "EUR", "it-it", "it"),
        Region("NL", "Netherlands (€)", "EUR", "nl-nl", "nl"),
        Region("US", "United States ($)", "USD", "en-us"),
        Region("CA", "Canada ($)", "CAD", "en-ca"),
        Region("AU", "Australia ($)", "AUD", "en-au"),
        Region("NZ", "New Zealand ($)", "NZD", "en-nz"),
    )
}
DEFAULT_REGION = "GB"

SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "CAD": "CA$", "AUD": "A$", "NZD": "NZ$"}


def region(code: str | None) -> Region:
    return REGIONS.get((code or "").upper(), REGIONS[DEFAULT_REGION])


def money(amount: float | None, currency: str, home: str = "") -> str:
    """£5.24, €12.99, US$9.99 (dollars are marked as US when the home currency isn't USD)."""
    if amount is None:
        return ""
    if amount == 0:
        return "Free"
    symbol = SYMBOLS.get(currency)
    if currency == "USD" and home and home != "USD":
        symbol = "US$"
    if symbol is None:
        return f"{amount:,.2f} {currency}"
    return f"{symbol}{amount:,.2f}"
