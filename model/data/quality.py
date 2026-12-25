"""Standardized timestamped data provenance and quality tracking (V2.0 Section 3).

Every major data feed record (odds, injuries, weather, lineups/pitchers/goalies,
team ratings) carries explicit provenance metadata so missing or fallback data is
never silently substituted without lowering confidence.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso_utc(ts: str | datetime | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string (or datetime) into a timezone-aware UTC datetime."""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    s = str(ts).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def quote_age_minutes(
    last_update: str | datetime | None,
    captured_utc: str | datetime | None,
    now_utc: datetime | None = None,
) -> tuple[float, str]:
    """Return (age_minutes, timestamp_source) for a sportsbook quote.

    Prefers the feed's own source timestamp (last_update). Falls back to
    retrieval timestamp (captured_utc) with explicit timestamp_source tagging.
    """
    ref = parse_iso_utc(now_utc) or datetime.now(timezone.utc)
    src_dt = parse_iso_utc(last_update)
    if src_dt is not None:
        return max(0.0, (ref - src_dt).total_seconds() / 60.0), "source_timestamp"
    cap_dt = parse_iso_utc(captured_utc)
    if cap_dt is not None:
        return max(0.0, (ref - cap_dt).total_seconds() / 60.0), "retrieval_fallback"
    return 0.0, "unknown"


@dataclass
class DataProvenance:
    """Standardized Section 3 metadata for any data record."""
    source: str
    source_timestamp: str | None = None
    retrieval_timestamp: str = field(default_factory=utc_now_iso)
    effective_date: str | None = None
    game_id: str | None = None
    team_id: str | None = None
    player_id: str | None = None
    completeness: float = 1.0           # 0.0 .. 1.0
    freshness_minutes: float | None = None
    confirmation_status: str = "confirmed"  # confirmed | expected | projected | unconfirmed | missing
    fallback_status: str = "none"           # none | fallback_used | stale_fallback | missing
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DataQuality:
    """Aggregated data-quality summary attached to a GameContext or Projection."""
    completeness: float = 1.0
    confidence_multiplier: float = 1.0
    fallbacks: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    stale_feeds: list[str] = field(default_factory=list)
    degraded_reasons: list[str] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)

    def record_provenance(self, prov: DataProvenance) -> None:
        self.provenance.append(prov.to_dict())
        if prov.completeness < self.completeness:
            self.completeness = round(max(0.0, prov.completeness), 3)

    def mark_fallback(self, reason: str, penalty_mult: float = 0.88) -> None:
        if reason not in self.fallbacks:
            self.fallbacks.append(reason)
            self.confidence_multiplier = round(max(0.35, self.confidence_multiplier * penalty_mult), 3)

    def mark_missing(self, field_name: str, penalty_mult: float = 0.85) -> None:
        if field_name not in self.missing_fields:
            self.missing_fields.append(field_name)
            self.confidence_multiplier = round(max(0.35, self.confidence_multiplier * penalty_mult), 3)
            self.completeness = round(max(0.0, self.completeness - 0.15), 3)

    def mark_stale(self, feed_name: str, penalty_mult: float = 0.90) -> None:
        if feed_name not in self.stale_feeds:
            self.stale_feeds.append(feed_name)
            self.confidence_multiplier = round(max(0.35, self.confidence_multiplier * penalty_mult), 3)

    def mark_degraded(self, reason: str, penalty_mult: float = 0.90) -> None:
        if reason not in self.degraded_reasons:
            self.degraded_reasons.append(reason)
            self.confidence_multiplier = round(max(0.35, self.confidence_multiplier * penalty_mult), 3)

    @property
    def all_degraded_reasons(self) -> list[str]:
        out: list[str] = []
        for r in (*self.degraded_reasons, *self.fallbacks, *self.missing_fields, *self.stale_feeds):
            if r not in out:
                out.append(r)
        return out

    @property
    def degraded(self) -> bool:
        return bool(self.degraded_reasons or self.fallbacks or self.missing_fields or self.stale_feeds or self.confidence_multiplier < 0.90)

    def to_dict(self) -> dict[str, Any]:
        return {
            "completeness": self.completeness,
            "confidence_multiplier": self.confidence_multiplier,
            "degraded": self.degraded,
            "fallbacks": list(self.fallbacks),
            "missing_fields": list(self.missing_fields),
            "stale_feeds": list(self.stale_feeds),
            "degraded_reasons": self.all_degraded_reasons,
            "provenance": list(self.provenance),
        }
