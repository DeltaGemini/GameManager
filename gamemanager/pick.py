"""'What should I play?': one game picked at random from the games you own,
narrowed by store, system, genre, playing status and collection."""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from dataclasses import dataclass

from .importers import SOURCE_ORDER, source_info
from .library import PLAY_STATUS_KEYS, Game

# Statuses worth suggesting unless asked otherwise: not finished or dropped.
OPEN = "open"


@dataclass
class Filters:
    src: str = ""
    system: str = ""
    genre: str = ""
    status: str = OPEN  # "open" (not set, backlog or playing), "" (any) or one status
    col: int | None = None


def genres(g: Game) -> list[str]:
    return [p.strip() for p in re.split(r"[,/;|]", g.genre or "") if p.strip()]


def system_of(g: Game) -> str:
    """The system a game is played on, for the System filter."""
    if g.system:
        return g.system
    if "pc" in g.groups:
        return "PC"
    consoles = [source_info(s)["label"] for s in g.owned_sources if source_info(s)["group"] == "console"]
    return consoles[0] if consoles else "Console"


def options(games: list[Game]) -> dict[str, list]:
    owned = [g for g in games if g.owned]
    present = {s for g in owned for s in g.owned_sources}
    return {
        "sources": [(s, source_info(s)["label"]) for s in SOURCE_ORDER if s in present],
        "systems": sorted({system_of(g) for g in owned}, key=str.lower),
        "genres": sorted({x for g in owned for x in genres(g)}, key=str.lower),
    }


def matches(g: Game, f: Filters) -> bool:
    if not g.owned:
        return False
    if f.src and f.src not in g.owned_sources:
        return False
    if f.system and system_of(g) != f.system:
        return False
    if f.genre and f.genre.lower() not in (x.lower() for x in genres(g)):
        return False
    if f.status == OPEN and g.play_status in ("played", "dropped"):
        return False
    if f.status == "none" and g.play_status:
        return False
    if f.status == "unplayed" and not g.unplayed:
        return False
    if f.status in PLAY_STATUS_KEYS and g.play_status != f.status:
        return False
    return not (f.col is not None and f.col not in g.collections)


def choose(
    games: list[Game], f: Filters, skip: int | None = None, rng: Callable[[list], Game] | None = None
) -> tuple[Game | None, int]:
    """(the picked game or None, how many games it was picked from). The game
    just shown is skipped when there is another to pick."""
    pool = [g for g in games if matches(g, f)]
    choices = [g for g in pool if g.id != skip] or pool
    if not choices:
        return None, 0
    pick = rng or random.choice  # noqa: S311 - a game suggestion, not security
    return pick(choices), len(pool)
