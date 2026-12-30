"""Normalized records shared by fetchers, models and storage."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

from data.quality import utc_now_iso


@dataclass
class TeamSide:
    team_id: str
    abbr: str
    name: str
    record: str | None = None
    score: int | None = None


@dataclass
class MarketLine:
    """One sportsbook's snapshot of a game's main markets.

    Conventions:
      spread_home: the home team's spread (negative = home favoured).
      Moneylines and prices are American odds.
    """
    book: str
    spread_home: float | None = None
    spread_home_price: int | None = None
    spread_away_price: int | None = None
    total: float | None = None
    over_price: int | None = None
    under_price: int | None = None
    ml_home: int | None = None
    ml_away: int | None = None
    open_spread_home: float | None = None
    open_total: float | None = None
    open_ml_home: int | None = None
    open_ml_away: int | None = None
    source: str | None = None
    last_update: str | None = None
    captured_utc: str = field(default_factory=utc_now_iso)
    timestamp_source: str = "retrieval_fallback"  # source_timestamp | retrieval_fallback
    source_updated_utc: str | None = None
    unknown_source_timestamp: bool = True
    market_timestamps: dict[str, str | None] = field(default_factory=dict)
    quarantined_markets: list[str] = field(default_factory=list)
    validation_warnings: list[str] = field(default_factory=list)
    provider_quality_score: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Game:
    sport: str
    event_id: str
    start_utc: datetime
    home: TeamSide
    away: TeamSide
    status: str = "STATUS_SCHEDULED"   # e.g. STATUS_SCHEDULED, STATUS_IN_PROGRESS, STATUS_FINAL
    venue_name: str | None = None
    venue_indoor: bool | None = None
    neutral_site: bool = False
    week: int | None = None
    lines: list[MarketLine] = field(default_factory=list)
    espn_weather: dict | None = None
    odds_check: dict | None = None

    @property
    def label(self) -> str:
        return f"{self.away.abbr} @ {self.home.abbr}"

    @property
    def primary_line(self) -> MarketLine | None:
        return self.lines[0] if self.lines else None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start_utc"] = self.start_utc.astimezone(timezone.utc).isoformat()
        return d
