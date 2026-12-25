"""Maps sport -> real ProjectionEngine."""
from __future__ import annotations

from models.adjustments import InjuryAdjustment, TrendAdjustment, WeatherAdjustment
from models.base import PlaceholderEngine, ProjectionEngine
from models.mlb import MLBEngine
from models.nba import NBAEngine
from models.nfl import NFLEngine
from models.nhl import NHLEngine

_ENGINE_CACHE: dict[str, ProjectionEngine] = {}


def get_engine(sport: str) -> ProjectionEngine:
    sp = sport.lower()
    if sp in _ENGINE_CACHE:
        return _ENGINE_CACHE[sp]
    adjs = [InjuryAdjustment(), WeatherAdjustment(), TrendAdjustment()]
    cls_map = {
        "nfl": NFLEngine,
        "nba": NBAEngine,
        "nhl": NHLEngine,
        "mlb": MLBEngine,
    }
    cls = cls_map.get(sp)
    engine: ProjectionEngine = cls(adjustments=adjs) if cls else PlaceholderEngine(sp, adjustments=adjs)
    _ENGINE_CACHE[sp] = engine
    return engine
