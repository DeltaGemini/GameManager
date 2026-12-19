"""Wishlist price alerts: "tell me when it costs less than £10".

Each wishlist game can have one target price, in the price country's currency.
Whenever its prices are looked up (by hand, "Check wishlist prices" or after
the scheduled sync), the cheapest offer in that currency is compared with the
target. A drop below it is told once through ntfy; it is told again only if
the price falls further, or after it went back above the target and drops
again.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..db import Database

MAX_TARGET = 100_000.0


@dataclass
class Drop:
    game_id: int
    title: str
    target: float
    price: float
    currency: str
    store: str
    url: str


class PriceAlerts:
    def __init__(self, db: Database):
        self.db = db

    def get(self, game_id: int) -> dict | None:
        row = self.db.one("SELECT * FROM price_alerts WHERE game_id = ?", (game_id,))
        return dict(row) if row else None

    def set(self, game_id: int, target: float, currency: str) -> None:
        self.db.execute(
            "INSERT INTO price_alerts(game_id, target, currency) VALUES (?, ?, ?) "
            "ON CONFLICT(game_id) DO UPDATE SET target = excluded.target, currency = excluded.currency, "
            "notified_price = NULL, notified_at = NULL",
            (game_id, round(target, 2), currency),
        )

    def remove(self, game_id: int) -> None:
        self.db.execute("DELETE FROM price_alerts WHERE game_id = ?", (game_id,))

    def all(self) -> list[dict]:
        rows = self.db.query(
            "SELECT a.*, g.title FROM price_alerts a JOIN games g ON g.id = a.game_id ORDER BY g.title COLLATE NOCASE"
        )
        return [dict(r) for r in rows]

    def game_ids(self) -> list[int]:
        return [r["game_id"] for r in self.db.query("SELECT game_id FROM price_alerts")]

    def check(self, game_id: int, title: str, payload: dict) -> Drop | None:
        """Compare a fresh look-up with the game's target. Returns a Drop to tell
        about, or None. Remembers what was told."""
        alert = self.get(game_id)
        if alert is None:
            return None
        offers = [
            o
            for block in payload.get("games") or []
            for o in block.get("offers") or []
            if o.get("price") is not None and o.get("currency") == alert["currency"]
        ]
        if not offers:
            return None  # nothing priced in this currency this time: change nothing
        best = min(offers, key=lambda o: o["price"])
        price = float(best["price"])
        if price >= alert["target"]:
            if alert["notified_price"] is not None:
                # Back above the target: the next drop is news again.
                self.db.execute(
                    "UPDATE price_alerts SET notified_price = NULL, notified_at = NULL WHERE game_id = ?",
                    (game_id,),
                )
            return None
        if alert["notified_price"] is not None and price >= alert["notified_price"] - 0.005:
            return None  # already told about this price (or a lower one)
        self.db.execute(
            "UPDATE price_alerts SET notified_price = ?, notified_at = datetime('now') WHERE game_id = ?",
            (price, game_id),
        )
        return Drop(
            game_id=game_id,
            title=title,
            target=alert["target"],
            price=price,
            currency=alert["currency"],
            store=str(best.get("store_label") or ""),
            url=str(best.get("url") or ""),
        )
