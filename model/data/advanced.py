"""Public advanced team & player stats: nflverse (EPA), MoneyPuck (xG/GSAx), pbpstats (NBA)."""
from __future__ import annotations

import io

import pandas as pd

from data import http

NFLVERSE_GAMES = "https://github.com/nflverse/nfldata/raw/master/data/games.csv"
NFLVERSE_PBP = "https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_{season}.csv.gz"
NFLVERSE_INJ = "https://github.com/nflverse/nflverse-data/releases/download/injuries/injuries_{season}.csv"
MONEYPUCK_TEAMS = "https://moneypuck.com/moneypuck/playerData/seasonSummary/{season}/regular/teams.csv"
MONEYPUCK_SKATERS = "https://moneypuck.com/moneypuck/playerData/seasonSummary/{season}/regular/skaters.csv"
MONEYPUCK_TEAM_GAMES = "https://moneypuck.com/moneypuck/playerData/teamGameByGame/{season}/regular/{team}.csv"
MONEYPUCK_GOALIES = "https://moneypuck.com/moneypuck/playerData/seasonSummary/{season}/regular/goalies.csv"
MAX_STALE = 36 * 3600   # season totals barely move in a day
PBPSTATS_TEAMS = "https://api.pbpstats.com/get-totals/nba"


def nflverse_games() -> pd.DataFrame:
    """Schedules + closing lines (spread_line is home-favoured positive) + results, 1999-present."""
    return pd.read_csv(io.BytesIO(http.get(NFLVERSE_GAMES, as_json=False, cache_seconds=3600)), low_memory=False)


def nflverse_pbp(season: int) -> pd.DataFrame:
    raw = http.get(NFLVERSE_PBP.format(season=season), as_json=False, cache_seconds=3600, timeout=120)
    return pd.read_csv(io.BytesIO(raw), compression="gzip", low_memory=False)


def nflverse_injuries(season: int) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(http.get(NFLVERSE_INJ.format(season=season), as_json=False, cache_seconds=3600)))


def nfl_team_epa(season: int) -> pd.DataFrame:
    """Offensive and defensive EPA/play per team for a season (regular + post)."""
    p = nflverse_pbp(season)
    p = p[p["epa"].notna() & p["posteam"].notna()]
    off = p.groupby("posteam")["epa"].mean().rename("off_epa_play")
    dfn = p.groupby("defteam")["epa"].mean().rename("def_epa_play")
    plays = p.groupby("posteam")["epa"].size().rename("off_plays")
    df = pd.concat([off, dfn, plays], axis=1)
    df["net_epa_play"] = df["off_epa_play"] - df["def_epa_play"]
    return df.sort_values("net_epa_play", ascending=False)


def moneypuck_teams(season: int = 2026) -> pd.DataFrame:
    return pd.read_csv(io.StringIO(http.get(MONEYPUCK_TEAMS.format(season=season), as_json=False,
                                           cache_seconds=3600).decode("utf-8")))


def moneypuck_goalies(season: int = 2026) -> pd.DataFrame:
    return pd.read_csv(io.StringIO(http.get(MONEYPUCK_GOALIES.format(season=season), as_json=False,
                                           cache_seconds=3600).decode("utf-8")))


def moneypuck_skaters(season: int) -> pd.DataFrame:
    """Official downloadable MoneyPuck five-on-five player season stats (non-commercial research)."""
    raw = http.get(MONEYPUCK_SKATERS.format(season=season), as_json=False, cache_seconds=3600, timeout=40)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def moneypuck_team_games(season: int, team: str) -> pd.DataFrame:
    """Official downloadable team game-by-game expected-goals file."""
    raw = http.get(MONEYPUCK_TEAM_GAMES.format(season=season, team=team), as_json=False, cache_seconds=3600, timeout=20)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nba_team_totals(season: str = "2026-27") -> pd.DataFrame:
    """pbpstats team totals; pace and ratings derived from possessions and points."""
    j = http.get(PBPSTATS_TEAMS, params={"Season": season, "SeasonType": "Regular Season", "Type": "Team"},
                 cache_seconds=1800, stale_seconds=MAX_STALE)
    return pd.DataFrame(j.get("multi_row_table_data", []))


def nba_player_totals(season: str = "2026-27") -> pd.DataFrame:
    """pbpstats player season totals (minutes, points, assists, rebounds, usage, TS, +/-) with EntityId."""
    j = http.get(
        PBPSTATS_TEAMS,
        params={"Season": season, "SeasonType": "Regular Season", "Type": "Player"},
        cache_seconds=3600, stale_seconds=MAX_STALE,
    )
    return pd.DataFrame(j.get("multi_row_table_data", []))


# ── V2.2 Player-Level Feeds (verified free, cached) ──────────────────────────
NFLVERSE_PLAYER_WEEK = "https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{season}.csv"
NFLVERSE_SNAP_COUNTS = "https://github.com/nflverse/nflverse-data/releases/download/snap_counts/snap_counts_{season}.csv"
SDV_NBA_CURRENT_IMPACT = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_current_impact/nba_current_impact_{season_year}.csv"
SDV_NBA_INJURY_REPORT = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_injury_report/injury_report_{season_year}.csv"
SDV_NBA_TEAM_LOGS = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_team_game_logs/team_game_logs_{season_year}.csv"
SDV_NBA_PLAYER_LOGS = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_player_game_logs/player_game_logs_{season_year}.csv"
SDV_NHL_SKATER_BOX = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nhl_skater_boxscores/skater_box_{season_year}.csv"
SDV_NHL_GOALIE_BOX = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nhl_goalie_boxscores/goalie_box_{season_year}.csv"


def nhl_skater_boxscores(season_year: int, fresh: float = 3600) -> pd.DataFrame:
    """sportsdataverse NHL skater lines per game: shots on goal, goals, assists, points, time on ice."""
    raw = http.get(SDV_NHL_SKATER_BOX.format(season_year=season_year), as_json=False, cache_seconds=fresh, timeout=60, stale_seconds=MAX_STALE)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nflverse_player_week(season: int, fresh: float = 3600) -> pd.DataFrame:
    """Weekly NFL player EPA & usage stats (walk-forward safe when filtered to week <= max_week)."""
    raw = http.get(NFLVERSE_PLAYER_WEEK.format(season=season), as_json=False, cache_seconds=fresh, timeout=90)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nflverse_snap_counts(season: int, fresh: float = 3600) -> pd.DataFrame:
    """Weekly NFL player snap counts & snap shares (walk-forward safe when filtered to week <= max_week)."""
    raw = http.get(NFLVERSE_SNAP_COUNTS.format(season=season), as_json=False, cache_seconds=fresh, timeout=60)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nba_current_impact(season_year: int = 2027) -> pd.DataFrame:
    """sportsdataverse point-in-time NBA player O/D impact per 100 poss (strictly walk-forward safe via as_of)."""
    raw = http.get(SDV_NBA_CURRENT_IMPACT.format(season_year=season_year), as_json=False, cache_seconds=3600, timeout=60, stale_seconds=MAX_STALE)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nba_injury_report_archive(season_year: int = 2026) -> pd.DataFrame:
    """sportsdataverse archived timestamped NBA injury reports (report_datetime UTC)."""
    raw = http.get(SDV_NBA_INJURY_REPORT.format(season_year=season_year), as_json=False, cache_seconds=86400, timeout=90)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nba_player_game_logs(season_year: int = 2026) -> pd.DataFrame:
    """sportsdataverse NBA player game logs (minutes, player_id, player_name, team, game_date)."""
    raw = http.get(SDV_NBA_PLAYER_LOGS.format(season_year=season_year), as_json=False, cache_seconds=86400, timeout=90)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)


def nba_season_logs(season_year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """This season's (team game logs, player game logs), refreshed hourly. Used by the live lineup model."""
    out = []
    for url in (SDV_NBA_TEAM_LOGS, SDV_NBA_PLAYER_LOGS):
        raw = http.get(url.format(season_year=season_year), as_json=False, cache_seconds=3600, timeout=90, stale_seconds=MAX_STALE)
        out.append(pd.read_csv(io.BytesIO(raw), low_memory=False))
    return out[0], out[1]


def nhl_goalie_boxscores(season_year: int = 2026) -> pd.DataFrame:
    """sportsdataverse NHL goalie boxscores (starter flag, saves, shots_against, goals_against, toi, game_date)."""
    raw = http.get(SDV_NHL_GOALIE_BOX.format(season_year=season_year), as_json=False, cache_seconds=86400, timeout=60)
    return pd.read_csv(io.BytesIO(raw), low_memory=False)
