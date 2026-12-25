"""Projection output and abstract engine interface.

Each sport plugs in its own ProjectionEngine subclass in models/<sport>.py.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from data.quality import DataQuality, utc_now_iso
from data.types import Game


@dataclass
class GameContext:
    """All non-odds inputs a projection engine may use for a game."""
    injuries: dict[str, list[dict]] = field(default_factory=dict)
    weather: dict | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    data_quality: DataQuality = field(default_factory=DataQuality)
    captured_utc: str = field(default_factory=utc_now_iso)


@dataclass
class Projection:
    sport: str
    event_id: str
    model_name: str
    proj_margin_home: float | None = None    # expected home_score - away_score
    proj_total: float | None = None
    home_win_prob: float | None = None
    proj_home_score: float | None = None
    proj_away_score: float | None = None
    sigma_margin_mult: float = 1.0
    sigma_total_mult: float = 1.0
    confidence: float = 0.0                  # 0..1; 0 for placeholder
    adjustments: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    data_quality: dict[str, Any] = field(default_factory=lambda: DataQuality().to_dict())
    generated_utc: str = field(default_factory=utc_now_iso)
    uncertainty: dict[str, Any] = field(default_factory=dict)
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    simulation: dict[str, Any] = field(default_factory=dict)

    @property
    def is_ready(self) -> bool:
        return any(x is not None for x in (self.proj_margin_home, self.proj_total, self.home_win_prob))

    @property
    def data_degraded(self) -> bool:
        return bool((self.data_quality or {}).get("degraded", False))

    def to_dict(self) -> dict:
        return asdict(self)


class Adjustment:
    """Pre-distribution or diagnostic adjustment hook."""
    name: str = "base"

    def apply(self, game: Game, ctx: GameContext, proj: Projection) -> Projection:
        return proj


class ProjectionEngine:
    name: str = "base"

    def __init__(self, sport: str, adjustments: list[Adjustment] | None = None):
        self.sport = sport
        self.adjustments = adjustments or []

    def project_raw(self, game: Game, ctx: GameContext) -> Projection:
        raise NotImplementedError

    def project(self, game: Game, ctx: GameContext) -> Projection:
        proj = self.project_raw(game, ctx)
        for adj in self.adjustments:
            proj = adj.apply(game, ctx, proj)
        return proj


class PlaceholderEngine(ProjectionEngine):
    name = "placeholder_v0"

    def project_raw(self, game: Game, ctx: GameContext) -> Projection:
        return Projection(sport=game.sport, event_id=game.event_id, model_name=self.name)
