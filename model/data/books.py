"""Canonical sportsbook keys, display names, sharpness weights and roles.

Keys follow The Odds API bookmaker keys so every provider stores the same book id.
"""
from __future__ import annotations

BOOK_DISPLAY = {
    "pinnacle": "Pinnacle",
    "betonlineag": "BetOnline",
    "draftkings": "DraftKings",
    "fanduel": "FanDuel",
    "betmgm": "BetMGM",
    "williamhill_us": "Caesars",
    "betrivers": "BetRivers",
    "espn_draftkings": "DraftKings (ESPN)",
}

# Sharpness weights for logit-space consensus (quant_defaults sharpness tiers:
# sharp 3.0, market maker 1.5, retail 1.0). Pinnacle highest, then BetOnline,
# then the US retail books.
BOOK_WEIGHTS = {
    "pinnacle": 3.0,
    "betonlineag": 2.0,
    "draftkings": 1.5,
    "fanduel": 1.5,
    "betmgm": 1.0,
    "williamhill_us": 1.0,
    "betrivers": 1.0,
    "espn_draftkings": 1.5,
}

# Books Russ can actually bet at (line shopping). Pinnacle is the sharp benchmark only.
RETAIL_BOOKS = ("draftkings", "fanduel", "betmgm", "williamhill_us", "betrivers", "betonlineag", "espn_draftkings")
SHARP_BOOKS = ("pinnacle",)

_ALIASES = {
    "draftkings": "draftkings", "dk": "draftkings", "draft kings": "draftkings",
    "fanduel": "fanduel", "fd": "fanduel",
    "betmgm": "betmgm", "mgm": "betmgm",
    "caesars": "williamhill_us", "williamhill_us": "williamhill_us", "william hill": "williamhill_us",
    "caesars sportsbook": "williamhill_us",
    "betonline": "betonlineag", "betonlineag": "betonlineag", "betonline.ag": "betonlineag",
    "betrivers": "betrivers", "bet rivers": "betrivers", "br": "betrivers",
    "pinnacle": "pinnacle",
}


def canonical_book(name: str | None) -> str:
    b = (name or "").strip().lower()
    if b in _ALIASES:
        return _ALIASES[b]
    for k, v in _ALIASES.items():
        if k in b:
            return v
    return b or "unknown"


def display_book(key: str | None) -> str:
    k = key or "unknown"
    return BOOK_DISPLAY.get(k, k)


def book_weight(key: str | None) -> float:
    return BOOK_WEIGHTS.get(key or "", 1.0)


def is_retail(key: str | None) -> bool:
    return (key or "") in RETAIL_BOOKS
