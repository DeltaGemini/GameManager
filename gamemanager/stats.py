"""Numbers about the library, for the Stats page. Games, not DLC."""

from __future__ import annotations

from collections import Counter

from .importers import SOURCE_ORDER, source_info
from .library import PLAY_STATUSES, Game
from .pick import system_of


def _rows(
    counter: Counter, total: int, order: list[str] | None = None, labels: dict | None = None
) -> list[dict]:
    keys = order if order is not None else [k for k, _ in counter.most_common()]
    top = max(counter.values(), default=0) or 1
    out = []
    for k in keys:
        n = counter.get(k, 0)
        if not n:
            continue
        out.append(
            {
                "key": k,
                "label": (labels or {}).get(k, k),
                "n": n,
                "pct": round(100 * n / total) if total else 0,
                "bar": round(100 * n / top, 1),
            }
        )
    return out


def library_stats(games: list[Game], dlc_owned: int = 0, pending_pairs: int = 0) -> dict:
    owned = [g for g in games if g.owned]
    wish = [g for g in games if g.wishlist_only]
    total = len(owned)

    by_store = Counter(s for g in owned for s in g.owned_sources)
    wish_store = Counter(s for g in wish for s in g.sources)
    by_system = Counter(system_of(g) for g in owned)
    decades = Counter(f"{(g.year // 10) * 10}s" if g.year else "Unknown" for g in owned)
    decade_order = sorted((k for k in decades if k != "Unknown"), reverse=True) + ["Unknown"]
    years = Counter(str(g.year) for g in owned if g.year)
    status = Counter(g.play_status or "none" for g in owned)

    multi = [g for g in owned if len(g.owned_sources) > 1]
    copies = sum(len(g.owned_sources) for g in owned)
    labels = {k: source_info(k)["label"] for k in SOURCE_ORDER}
    return {
        "owned": total,
        "wishlist": len(wish),
        "dlc": dlc_owned,
        "copies": copies,
        "multi": len(multi),
        "multi_pct": round(100 * len(multi) / total) if total else 0,
        "extra": copies - total,
        "pending_pairs": pending_pairs,
        "most_copies": sorted(multi, key=lambda g: (-len(g.owned_sources), g.title.lower()))[:5],
        "stores": _rows(by_store, total, SOURCE_ORDER, labels),
        "wish_stores": _rows(wish_store, len(wish), SOURCE_ORDER, labels),
        "systems": _rows(by_system, total),
        "decades": _rows(decades, total, decade_order),
        "years": _rows(years, total, sorted(years, reverse=True)[:10]),
        "status": _rows(
            status,
            total,
            [k for k, _ in PLAY_STATUSES] + ["none"],
            {**dict(PLAY_STATUSES), "none": "Not set"},
        ),
        "known_year": total - decades.get("Unknown", 0),
        "minutes": sum(g.playtime for g in owned),
        "tracked": sum(1 for g in owned if g.playtime_known),
        "unplayed": sum(1 for g in owned if g.unplayed),
        "most_played": sorted((g for g in owned if g.playtime), key=lambda g: -g.playtime)[:10],
    }
