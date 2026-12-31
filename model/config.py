"""Central configuration for the sports projections model.

All paths are relative to this file's directory so the project can be moved.
Secrets (e.g. an optional Odds API key) are read from environment variables only.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "storage"
DB_PATH = Path(os.environ.get("SPORTS_MODEL_DB", DATA_DIR / "sports_model.sqlite"))
CACHE_DIR = DATA_DIR / "cache"
OUTPUT_DIR = ROOT / "output"

LOCAL_TZ = "America/New_York"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
HTTP_TIMEOUT = 30
HTTP_RETRIES = 3

# Optional: The Odds API key unlocks multi-book line shopping (Pinnacle, DK, FD, ...).
ODDS_API_KEY = os.environ.get("ODDS_API_KEY") or None


def standalone_predictions() -> bool:
    """Opt-in research run: no current or historical sportsbook inputs at inference."""
    return os.environ.get("RUSSDEX_STANDALONE") == "1"


@dataclass(frozen=True)
class SportConfig:
    key: str                 # internal key
    espn_path: str           # ESPN sport/league path
    name: str
    markets: tuple = ("spread", "total", "moneyline")
    spread_label: str = "spread"
    spread_edge_pts: float = 1.5
    total_edge_pts: float = 2.0
    ml_edge_prob: float = 0.03
    min_ev: float = 0.015
    home_adv_pts: float = 1.6
    margin_sd: float = 13.5
    total_sd: float = 10.0
    outdoor_weather: bool = False
    extra: dict = field(default_factory=dict)


SPORTS: dict[str, SportConfig] = {
    "nfl": SportConfig("nfl", "football/nfl", "NFL", spread_edge_pts=1.0, total_edge_pts=1.5,
                       ml_edge_prob=0.025, home_adv_pts=1.6, margin_sd=13.5, total_sd=13.5,
                       outdoor_weather=True),
    "nba": SportConfig("nba", "basketball/nba", "NBA", spread_edge_pts=1.5, total_edge_pts=3.0,
                       ml_edge_prob=0.025, home_adv_pts=1.5, margin_sd=14.5, total_sd=19.5),
    "nhl": SportConfig("nhl", "hockey/nhl", "NHL", spread_label="puck line", spread_edge_pts=0.25,
                       total_edge_pts=0.3, ml_edge_prob=0.025, home_adv_pts=0.12, margin_sd=2.4,
                       total_sd=2.1),
    "mlb": SportConfig("mlb", "baseball/mlb", "MLB", spread_label="run line", spread_edge_pts=0.25,
                       total_edge_pts=0.35, ml_edge_prob=0.025, home_adv_pts=0.12, margin_sd=3.1,
                       total_sd=3.2, outdoor_weather=True),
}

# Kelly staking (aligned with quant_defaults.json)
KELLY_FRACTION = 0.25
KELLY_MAX_STAKE = 0.01   # 1.0% per-bet cap (1.5% per game, 5.0% per slate)


@dataclass(frozen=True)
class Venue:
    name: str
    lat: float
    lon: float
    roof: str   # "open", "dome", "retractable", "canopy"
    tz: str

    @property
    def weather_relevant(self) -> bool:
        return self.roof in ("open", "retractable", "canopy")


NFL_STADIUMS: dict[str, Venue] = {
    "ARI": Venue("State Farm Stadium", 33.5276, -112.2626, "retractable", "America/Phoenix"),
    "ATL": Venue("Mercedes-Benz Stadium", 33.7554, -84.4008, "retractable", "America/New_York"),
    "BAL": Venue("M&T Bank Stadium", 39.2780, -76.6227, "open", "America/New_York"),
    "BUF": Venue("Highmark Stadium", 42.7738, -78.7870, "open", "America/New_York"),
    "CAR": Venue("Bank of America Stadium", 35.2258, -80.8528, "open", "America/New_York"),
    "CHI": Venue("Soldier Field", 41.8623, -87.6167, "open", "America/Chicago"),
    "CIN": Venue("Paycor Stadium", 39.0955, -84.5161, "open", "America/New_York"),
    "CLE": Venue("Huntington Bank Field", 41.5061, -81.6995, "open", "America/New_York"),
    "DAL": Venue("AT&T Stadium", 32.7473, -97.0945, "retractable", "America/Chicago"),
    "DEN": Venue("Empower Field at Mile High", 39.7439, -105.0201, "open", "America/Denver"),
    "DET": Venue("Ford Field", 42.3400, -83.0456, "dome", "America/Detroit"),
    "GB": Venue("Lambeau Field", 44.5013, -88.0622, "open", "America/Chicago"),
    "HOU": Venue("NRG Stadium", 29.6847, -95.4107, "retractable", "America/Chicago"),
    "IND": Venue("Lucas Oil Stadium", 39.7601, -86.1639, "retractable", "America/Indiana/Indianapolis"),
    "JAX": Venue("EverBank Stadium", 30.3239, -81.6373, "open", "America/New_York"),
    "KC": Venue("Arrowhead Stadium", 39.0489, -94.4839, "open", "America/Chicago"),
    "LV": Venue("Allegiant Stadium", 36.0909, -115.1833, "dome", "America/Los_Angeles"),
    "LAC": Venue("SoFi Stadium", 33.9535, -118.3392, "canopy", "America/Los_Angeles"),
    "LAR": Venue("SoFi Stadium", 33.9535, -118.3392, "canopy", "America/Los_Angeles"),
    "MIA": Venue("Hard Rock Stadium", 25.9580, -80.2389, "open", "America/New_York"),
    "MIN": Venue("U.S. Bank Stadium", 44.9736, -93.2575, "dome", "America/Chicago"),
    "NE": Venue("Gillette Stadium", 42.0909, -71.2643, "open", "America/New_York"),
    "NO": Venue("Caesars Superdome", 29.9511, -90.0812, "dome", "America/Chicago"),
    "NYG": Venue("MetLife Stadium", 40.8135, -74.0745, "open", "America/New_York"),
    "NYJ": Venue("MetLife Stadium", 40.8135, -74.0745, "open", "America/New_York"),
    "PHI": Venue("Lincoln Financial Field", 39.9008, -75.1675, "open", "America/New_York"),
    "PIT": Venue("Acrisure Stadium", 40.4468, -80.0158, "open", "America/New_York"),
    "SF": Venue("Levi's Stadium", 37.4030, -121.9700, "open", "America/Los_Angeles"),
    "SEA": Venue("Lumen Field", 47.5952, -122.3316, "open", "America/Los_Angeles"),
    "TB": Venue("Raymond James Stadium", 27.9759, -82.5033, "open", "America/New_York"),
    "TEN": Venue("Nissan Stadium", 36.1665, -86.7713, "open", "America/Chicago"),
    "WSH": Venue("Northwest Stadium", 38.9077, -76.8645, "open", "America/New_York"),
}

MLB_STADIUMS: dict[str, Venue] = {
    "ARI": Venue("Chase Field", 33.4455, -112.0667, "retractable", "America/Phoenix"),
    "ATH": Venue("Sutter Health Park", 38.5802, -121.5136, "open", "America/Los_Angeles"),
    "ATL": Venue("Truist Park", 33.8908, -84.4678, "open", "America/New_York"),
    "BAL": Venue("Oriole Park at Camden Yards", 39.2839, -76.6217, "open", "America/New_York"),
    "BOS": Venue("Fenway Park", 42.3467, -71.0972, "open", "America/New_York"),
    "CHC": Venue("Wrigley Field", 41.9484, -87.6553, "open", "America/Chicago"),
    "CHW": Venue("Rate Field", 41.8299, -87.6338, "open", "America/Chicago"),
    "CIN": Venue("Great American Ball Park", 39.0979, -84.5082, "open", "America/New_York"),
    "CLE": Venue("Progressive Field", 41.4962, -81.6852, "open", "America/New_York"),
    "COL": Venue("Coors Field", 39.7559, -104.9942, "open", "America/Denver"),
    "DET": Venue("Comerica Park", 42.3390, -83.0485, "open", "America/Detroit"),
    "HOU": Venue("Daikin Park", 29.7573, -95.3555, "retractable", "America/Chicago"),
    "KC": Venue("Kauffman Stadium", 39.0517, -94.4803, "open", "America/Chicago"),
    "LAA": Venue("Angel Stadium", 33.8003, -117.8827, "open", "America/Los_Angeles"),
    "LAD": Venue("Dodger Stadium", 34.0739, -118.2400, "open", "America/Los_Angeles"),
    "MIA": Venue("loanDepot park", 25.7781, -80.2197, "retractable", "America/New_York"),
    "MIL": Venue("American Family Field", 43.0280, -87.9712, "retractable", "America/Chicago"),
    "MIN": Venue("Target Field", 44.9817, -93.2776, "open", "America/Chicago"),
    "NYM": Venue("Citi Field", 40.7571, -73.8458, "open", "America/New_York"),
    "NYY": Venue("Yankee Stadium", 40.8296, -73.9262, "open", "America/New_York"),
    "PHI": Venue("Citizens Bank Park", 39.9061, -75.1665, "open", "America/New_York"),
    "PIT": Venue("PNC Park", 40.4469, -80.0057, "open", "America/New_York"),
    "SD": Venue("Petco Park", 32.7073, -117.1573, "open", "America/Los_Angeles"),
    "SF": Venue("Oracle Park", 37.7786, -122.3893, "open", "America/Los_Angeles"),
    "SEA": Venue("T-Mobile Park", 47.5914, -122.3325, "retractable", "America/Los_Angeles"),
    "STL": Venue("Busch Stadium", 38.6226, -90.1928, "open", "America/Chicago"),
    "TB": Venue("Tropicana Field", 27.7682, -82.6534, "dome", "America/New_York"),
    "TEX": Venue("Globe Life Field", 32.7473, -97.0832, "retractable", "America/Chicago"),
    "TOR": Venue("Rogers Centre", 43.6414, -79.3894, "retractable", "America/Toronto"),
    "WSH": Venue("Nationals Park", 38.8730, -77.0074, "open", "America/New_York"),
}

# 3-year Statcast run park factors (1.00 = neutral) & home-plate-to-CF compass azimuth (deg)
MLB_PARK_FACTORS: dict[str, tuple[float, float]] = {
    "ARI": (1.02, 0.0),   "ATH": (1.03, 55.0),  "ATL": (1.01, 145.0), "BAL": (0.98, 25.0),
    "BOS": (1.06, 45.0),  "CHC": (1.02, 35.0),  "CHW": (1.01, 130.0), "CIN": (1.07, 125.0),
    "CLE": (0.97, 15.0),  "COL": (1.16, 0.0),   "DET": (0.98, 155.0), "HOU": (1.01, 350.0),
    "KC":  (1.03, 45.0),  "LAA": (1.00, 45.0),  "LAD": (1.00, 25.0),  "MIA": (0.96, 135.0),
    "MIL": (0.99, 130.0), "MIN": (1.01, 90.0),  "NYM": (0.96, 15.0),  "NYY": (1.01, 75.0),
    "PHI": (1.03, 10.0),  "PIT": (0.98, 115.0), "SD":  (0.95, 0.0),   "SF":  (0.93, 85.0),
    "SEA": (0.91, 50.0),  "STL": (0.97, 60.0),  "TB":  (0.97, 45.0),  "TEX": (1.00, 40.0),
    "TOR": (1.01, 345.0), "WSH": (1.01, 25.0),
}

STADIUMS = {"nfl": NFL_STADIUMS, "mlb": MLB_STADIUMS}

# Team abbreviation normalization maps (ESPN -> external dataset)
ESPN_TO_NFLVERSE = {"WSH": "WAS", "LAR": "LA"}
NFLVERSE_TO_ESPN = {v: k for k, v in ESPN_TO_NFLVERSE.items()}

ESPN_TO_PBPSTATS_NBA = {
    "GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS",
}

ESPN_TO_MONEYPUCK_NHL = {
    "LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA",
}

MLB_ABBR_ALIASES = {
    "CWS": "CHW", "OAK": "ATH", "WAS": "WSH", "AZ": "ARI", "KCR": "KC",
    "SDP": "SD", "SFG": "SF", "TBR": "TB",
}


def norm_nfl(abbr: str) -> str:
    return ESPN_TO_NFLVERSE.get(abbr.upper(), abbr.upper())


def norm_nba(abbr: str) -> str:
    return ESPN_TO_PBPSTATS_NBA.get(abbr.upper(), abbr.upper())


def norm_nhl(abbr: str) -> str:
    return ESPN_TO_MONEYPUCK_NHL.get(abbr.upper(), abbr.upper())


def norm_mlb(abbr: str) -> str:
    return MLB_ABBR_ALIASES.get(abbr.upper(), abbr.upper())


def resolve_season(sport: str, as_of: "date | None" = None) -> "int | str":
    """Dynamically resolve the active league season for a sport from a date.

    - NFL: season year starts in Aug (Aug-Dec -> year, Jan-Jul -> year - 1).
    - NBA: "YYYY-YY" string starting in Sep (Sep-Dec -> Y-(Y+1), Jan-Aug -> (Y-1)-Y).
    - NHL: season start year starting in Sep (Sep-Dec -> year, Jan-Aug -> year - 1).
    - MLB: calendar year starting in Mar (Mar-Dec -> year, Jan-Feb -> year - 1).
    """
    from datetime import date as _date, datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    ref = as_of or _dt.now(_ZI(LOCAL_TZ)).date()
    sp = sport.lower()
    if sp == "nfl":
        return ref.year if ref.month >= 8 else ref.year - 1
    if sp == "nba":
        y = ref.year if ref.month >= 9 else ref.year - 1
        return f"{y}-{str(y + 1)[-2:]}"
    if sp == "nhl":
        return ref.year if ref.month >= 9 else ref.year - 1
    if sp == "mlb":
        return ref.year if ref.month >= 3 else ref.year - 1
    return ref.year


def resolve_season_end_year(sport: str, as_of: "date | None" = None) -> int:
    """Return the ending calendar year of the active season (useful for NBA/NHL feeds)."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    ref = as_of or _dt.now(_ZI(LOCAL_TZ)).date()
    sp = sport.lower()
    if sp in ("nba", "nhl"):
        return ref.year + 1 if ref.month >= 9 else ref.year
    return int(resolve_season(sp, ref))
