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
    "special",
    "legendary",
    "hd",
    "legacy",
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


# Words that make a title a different product, not another copy of the game:
# "Game" and "Game Remake" or "Game Demo" should never be merged.
DISTINCT_WORDS = {
    "remake",
    "reboot",
    "demo",
    "prologue",
    "playtest",
    "beta",
    "alpha",
    "soundtrack",
    "ost",
    "artbook",
    "dlc",
    "expansion",
    "season",
    "pass",
    "vr",
    "server",
    "editor",
    "sdk",
    "tools",
}

_YEAR_IN_BRACKETS = re.compile(r"[(\[]\s*((?:19|20)\d\d)\s*[)\]]")


def _split_year(title: str) -> tuple[str, int | None]:
    """'Tomb Raider (2013)' -> ('Tomb Raider', 2013). Stores add the year to tell
    a reboot from the original, so it counts as the release year, not a number."""
    m = _YEAR_IN_BRACKETS.search(title)
    if not m:
        return title, None
    return (title[: m.start()] + title[m.end() :]).strip(), int(m.group(1))


def _numerals(key: str) -> str:
    """Roman numerals as digits, so 'grand theft auto v' equals 'grand theft auto 5'."""
    return " ".join(_ROMAN.get(w, w) for w in key.split())


def _close_word(a: str, b: str) -> bool:
    """A one-letter typo in a longer word: 'Baldurs' / 'Baldur's', 'Colour' / 'Color'."""
    if a == b:
        return True
    if a.isdigit() or b.isdigit() or min(len(a), len(b)) < 5:
        return False
    return levenshtein(a, b) <= 1


def duplicate_reason(
    a: str,
    b: str,
    *,
    year_a: int | None = None,
    year_b: int | None = None,
    igdb_a: int | None = None,
    igdb_b: int | None = None,
) -> tuple[int, str] | None:
    """Return (score 0-100, reason) if two titles look like the same game.

    Games in one series share most of their title, so a fuzzy "looks alike"
    test flags sequels ("Grand Theft Auto V" and "IV"). Instead a pair has to
    pass every one of these:

    * IGDB, when both games were looked up there, decides: the same id is the
      same game, and different ids are different games unless the titles only
      differ by an edition name ("Skyrim" and "Skyrim Special Edition" have
      their own IGDB pages but are still one game to keep).
    * Sequel numbers must agree, Roman or not ("V" = "5", "IV" is not "V").
    * Any other word must agree too: a subtitle ("Origins", "Unity") or a word
      such as "Remake" or "Demo" makes it another game. Only edition names
      (Definitive, GOTY, Enhanced, Remastered...) and spelling slips are let go.
    * Release years far apart point to a remake or reboot under the same name.
    """
    if igdb_a and igdb_b and igdb_a == igdb_b:
        return 99, "Same game on IGDB"
    ta, ya = _split_year(a)
    tb, yb = _split_year(b)
    year_a, year_b = ya or year_a, yb or year_b
    if title_numbers(ta) != title_numbers(tb):
        return None
    wa, wb = set(strict_key(ta).split()), set(strict_key(tb).split())
    if (wa & DISTINCT_WORDS) != (wb & DISTINCT_WORDS):
        return None

    la, lb = _numerals(loose_key(ta)), _numerals(loose_key(tb))
    if not la or not lb:
        return None
    if strict_key(ta) == strict_key(tb):
        found = (98, "Same title, different capitals or punctuation")
    elif _numerals(strict_key(ta)) == _numerals(strict_key(tb)):
        found = (96, "Same title, one writes the number in Roman numerals")
    elif la == lb:
        found = (92, "Same title apart from an edition name")
    elif la.replace(" ", "") == lb.replace(" ", ""):
        found = (90, "Same title apart from spaces, apostrophes or an edition name")
    else:
        xa, xb = la.split(), lb.split()
        if (
            len(xa) != len(xb)
            or len(la) < 6
            or not all(_close_word(p, q) for p, q in zip(xa, xb, strict=True))
        ):
            return None
        found = (85, "Same title apart from a spelling slip")

    if igdb_a and igdb_b and found[0] <= 85:
        return None  # IGDB knows them as two games and the titles differ in more than edition
    if igdb_a and igdb_b:
        found = (found[0] - 15, found[1] + "; IGDB lists them as separate releases")
    if year_a and year_b and abs(year_a - year_b) > 2:
        # Same name, years apart: a remake or reboot ("Tomb Raider" 1996 and
        # 2013), or an edition sold much later. Show it, but lower down.
        found = (found[0] - 30, found[1] + f"; released {min(year_a, year_b)} and {max(year_a, year_b)}")
    return found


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


@lru_cache(maxsize=65536)
def title_numbers(title: str) -> tuple[str, ...]:
    """The numbers in a title (Roman numerals counted), which must agree for a match."""
    words = re.findall(r"[a-z0-9]+", strict_key(title))
    return tuple(_ROMAN.get(w, w).lstrip("0") or "0" for w in words if w.isdigit() or w in _ROMAN)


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
