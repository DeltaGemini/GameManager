"""Title normalisation and duplicate detection."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

EDITION_WORDS = {
    "the",
    "definitive",
    "edition",
    "gold",
    "deluxe",
    "goty",
    "game",
    "of",
    "year",
    "remastered",
    "complete",
    "ultimate",
    "premium",
    "standard",
    "enhanced",
    "directors",
    "director",
    "cut",
    "collectors",
    "anniversary",
}


@lru_cache(maxsize=65536)
def strict_key(title: str) -> str:
    """Case, accent and punctuation-insensitive key. Equal keys are the same game."""
    s = re.sub(r"[™®©]", "", title)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=65536)
def loose_key(title: str) -> str:
    """Like strict_key but also drops edition words such as 'Definitive Edition'."""
    words = [w for w in strict_key(title).split() if w not in EDITION_WORDS]
    return " ".join(words)


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, loose_key(a), loose_key(b)).ratio()


def duplicate_reason(a: str, b: str) -> tuple[int, str] | None:
    """Return (score 0-100, reason) if two titles look like the same game."""
    if strict_key(a) == strict_key(b):
        return 98, "Same title, different capitals or punctuation"
    la, lb = loose_key(a), loose_key(b)
    if la and la == lb:
        return 92, "Same title apart from an edition name"
    if la and lb and (la.startswith(lb + " ") or lb.startswith(la + " ")) and min(len(la), len(lb)) >= 6:
        return 80, "One title extends the other"
    if min(len(la), len(lb)) < 6:
        return None
    # The full comparison is slow; skip pairs that cannot reach 0.9 anyway.
    m = SequenceMatcher(None, la, lb)
    if m.real_quick_ratio() < 0.9 or m.quick_ratio() < 0.9:
        return None
    ratio = m.ratio()
    if ratio >= 0.9:
        return int(ratio * 100), "Very similar titles"
    return None


def matches_query(query: str, *fields: str) -> bool:
    q = loose_key(query) or strict_key(query)
    if not q:
        return True
    hay = " ".join(strict_key(f) for f in fields if f)
    return all(word in hay for word in q.split())


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


_ROMAN = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}


def title_numbers(title: str) -> list[str]:
    """The numbers in a title (Roman numerals counted), which must agree for a match."""
    words = re.findall(r"[a-z0-9]+", strict_key(title))
    return [_ROMAN.get(w, w).lstrip("0") or "0" for w in words if w.isdigit() or w in _ROMAN]


def title_score(candidate: str, title: str) -> float:
    """How well a search result's name matches a game's title, 0 to 1. A sequel
    ("Game 2" for "Game") scores 0, so it is never taken for the game."""
    if title_numbers(candidate) != title_numbers(title):
        return 0.0
    if loose_key(candidate) == loose_key(title):
        return 1.0
    return similarity(candidate, title)


def best_title_match(title: str, results: list, name=lambda r: r.get("name") or "", minimum: float = 0.8):
    """The result whose name best matches ``title``, or None if none is close enough."""
    best, best_score = None, 0.0
    for r in results:
        score = title_score(name(r), title)
        if score > best_score:
            best, best_score = r, score
    return best if best_score >= minimum else None
