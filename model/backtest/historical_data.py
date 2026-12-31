"""Historical Games & Closing-Proxy Odds Loaders (V2.1 — v2_data_research.md).

All downloads are cached locally under /workspace/sports-model/output/hist_cache/
so reruns are fast and reproducible.

Data-cleaning rules enforced (v2_data_research.md §1.2):
  - ESPN Core: drop any provider containing 'Live Odds', drop non-book providers
    without prices (consensus/teamrankings/accuscore), drop ML == 0, reject spread
    equal to juice (abs >= 40), reject MLB run lines where abs(line) != 1.5.
  - Action Network v2: drop is_live == True, ignore book 30 ('Open', unreliable),
    reject ML == 0, reject spread equal to juice, reject MLB/NHL spread != ±1.5.
  - Explicitly tags odds_source ('nflverse_closing', 'action_network_close_proxy',
    'espn_core_close_proxy') and is_closing_proxy = True for non-certified closes.
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import config
from data import advanced

ET = ZoneInfo(config.LOCAL_TZ)
HIST_CACHE_DIR = config.OUTPUT_DIR / "hist_cache"
HIST_CACHE_DIR.mkdir(parents=True, exist_ok=True)

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SportsModelV2/1.0"}

SDV_NBA_TEAM_LOGS = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "nba_stats_team_game_logs/team_game_logs_{season}.csv"
)
SDV_NHL_SCHEDULE = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "nhl_schedules/nhl_schedule_{season}.csv"
)
MONEYPUCK_ALL_TEAMS = (
    "https://moneypuck.com/moneypuck/playerData/careers/gameByGame/all_teams.csv"
)
MLB_SCHEDULE_URL = "https://statsapi.mlb.com/api/v1/schedule"
MLB_TEAMS_URL = "https://statsapi.mlb.com/api/v1/teams"
AN_V2_URL = "https://api.actionnetwork.com/web/v2/scoreboard/{sport}"

# Book IDs in Action Network v2 (v2_data_research.md §1.2B)
# Book 30 ('Open') is intentionally excluded as unreliable.
AN_BOOK_NAMES = {
    "15": "consensus",
    "68": "draftkings",
    "69": "fanduel",
    "71": "betrivers",
    "75": "betmgm",
}

# Action Network team abbr aliases -> canonical sport abbr
AN_ABBR_ALIASES: dict[str, dict[str, str]] = {
    "nba": {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX", "BRK": "BKN", "CHA": "CHA"},
    "nhl": {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA", "MON": "MTL", "WAS": "WSH", "VEG": "VGK"},
    "mlb": {"CWS": "CHW", "OAK": "ATH", "WAS": "WSH", "AZ": "ARI", "KCR": "KC", "SDP": "SD", "SFG": "SF", "TBR": "TB", "ATH": "ATH"},
}



PROBES_DIR = Path("/workspace/v25-data-probes")

NBA_FULL_NAME_TO_ABBR: dict[str, str] = {
    "ATLANTA HAWKS": "ATL", "BOSTON CELTICS": "BOS", "BROOKLYN NETS": "BKN",
    "CHARLOTTE HORNETS": "CHA", "CHICAGO BULLS": "CHI", "CLEVELAND CAVALIERS": "CLE",
    "DALLAS MAVERICKS": "DAL", "DENVER NUGGETS": "DEN", "DETROIT PISTONS": "DET",
    "GOLDEN STATE WARRIORS": "GSW", "HOUSTON ROCKETS": "HOU", "INDIANA PACERS": "IND",
    "LA CLIPPERS": "LAC", "LOS ANGELES CLIPPERS": "LAC", "LOS ANGELES LAKERS": "LAL",
    "LA LAKERS": "LAL", "MEMPHIS GRIZZLIES": "MEM", "MIAMI HEAT": "MIA",
    "MILWAUKEE BUCKS": "MIL", "MINNESOTA TIMBERWOLVES": "MIN",
    "NEW ORLEANS PELICANS": "NOP", "NEW YORK KNICKS": "NYK",
    "OKLAHOMA CITY THUNDER": "OKC", "ORLANDO MAGIC": "ORL",
    "PHILADELPHIA 76ERS": "PHI", "PHOENIX SUNS": "PHX", "PORTLAND TRAIL BLAZERS": "POR",
    "SACRAMENTO KINGS": "SAC", "SAN ANTONIO SPURS": "SAS", "TORONTO RAPTORS": "TOR",
    "UTAH JAZZ": "UTA", "WASHINGTON WIZARDS": "WAS",
}

def norm_team(sport: str, abbr: str) -> str:
    s = sport.lower()
    a = str(abbr or "").strip().upper()
    if s == "nfl":
        return config.NFLVERSE_TO_ESPN.get(a, a)
    if s == "nba":
        a = NBA_FULL_NAME_TO_ABBR.get(a, a)
        a = AN_ABBR_ALIASES["nba"].get(a, a)
        return config.norm_nba(a)
    if s == "nhl":
        a = AN_ABBR_ALIASES["nhl"].get(a, a)
        return config.norm_nhl(a)
    if s == "mlb":
        a = AN_ABBR_ALIASES["mlb"].get(a, a)
        return config.norm_mlb(a)
    return a


def _download_cached(url: str, dest: Path, *, timeout: int = 60, params: dict | None = None, max_age_seconds: float | None = None) -> Path:
    cached = dest.exists() and dest.stat().st_size > 0
    if cached and (max_age_seconds is None or 0 <= time.time()-dest.stat().st_mtime <= max_age_seconds):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            r.raise_for_status()
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(r.content)
            tmp.replace(dest)
            return dest
        except Exception as exc:
            last_err = exc
            time.sleep(0.5 * (attempt + 1))
    if cached:
        print(f"WARNING: score history refresh failed; keeping prior cache {dest.name}")
        return dest
    raise RuntimeError(f"Failed to download {url}: {last_err}")


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        s = str(val).strip()
        if s.upper() == "EVEN":
            return 100.0
        f = float(s)
        return None if pd.isna(f) else f
    except (TypeError, ValueError):
        return None


def clean_espn_core_odds(items: list[dict[str, Any]], sport: str) -> dict[str, Any] | None:
    """Clean ESPN Core odds items per v2_data_research.md §1.2A rules.

    Returns normalized closing-proxy odds dict or None if no valid non-live book exists.
    """
    s = sport.lower()
    skip_nonbook = {"consensus", "teamrankings", "accuscore"}
    candidates: list[dict[str, Any]] = []

    for item in items or []:
        prov = str((item.get("provider") or {}).get("name") or "").strip()
        prov_low = prov.lower()
        if not prov or "live odds" in prov_low:
            continue
        if any(nb in prov_low for nb in skip_nonbook):
            # Only keep if it actually has valid moneyline prices
            h_ml_chk = _to_float((item.get("homeTeamOdds") or {}).get("moneyLine"))
            a_ml_chk = _to_float((item.get("awayTeamOdds") or {}).get("moneyLine"))
            if not h_ml_chk or not a_ml_chk:
                continue

        hto = item.get("homeTeamOdds") or {}
        ato = item.get("awayTeamOdds") or {}

        # Prefer explicit close, fall back to current/top-level
        h_close = hto.get("close") or {}
        a_close = ato.get("close") or {}
        tot_close = item.get("close") or {}

        ml_h = _to_float((h_close.get("moneyLine") or {}).get("american")) or _to_float(hto.get("moneyLine"))
        ml_a = _to_float((a_close.get("moneyLine") or {}).get("american")) or _to_float(ato.get("moneyLine"))
        if ml_h == 0:
            ml_h = None
        if ml_a == 0:
            ml_a = None

        # Spread validation: reject juice-as-spread (abs >= 40) and MLB non-1.5 run lines
        sp_h = _to_float((h_close.get("pointSpread") or {}).get("american"))
        sp_h_odds = _to_float((h_close.get("spread") or {}).get("american"))
        sp_a_odds = _to_float((a_close.get("spread") or {}).get("american"))
        if sp_h is None or abs(sp_h) >= 40.0 or (s == "mlb" and abs(abs(sp_h) - 1.5) > 1e-6):
            sp_h = _to_float(item.get("spread"))
            if sp_h is not None and (abs(sp_h) >= 40.0 or (s == "mlb" and abs(abs(sp_h) - 1.5) > 1e-6)):
                sp_h = None

        tot = _to_float((tot_close.get("total") or {}).get("american"))
        over_odds = _to_float((tot_close.get("over") or {}).get("american"))
        under_odds = _to_float((tot_close.get("under") or {}).get("american"))
        if tot is None or tot <= 0 or (s == "nba" and tot < 150) or (s == "mlb" and tot < 4.5):
            tot = _to_float(item.get("overUnder"))
            if tot is not None and ((s == "nba" and tot < 150) or (s == "mlb" and tot < 4.5)):
                tot = None

        if ml_h is None and sp_h is None and tot is None:
            continue

        has_explicit_close = bool(h_close or tot_close)
        candidates.append({
            "provider": prov,
            "ml_home": ml_h,
            "ml_away": ml_a,
            "spread_home": sp_h,
            "spread_home_odds": sp_h_odds if sp_h_odds and sp_h_odds != 0 else -110.0,
            "spread_away_odds": sp_a_odds if sp_a_odds and sp_a_odds != 0 else -110.0,
            "total": tot,
            "over_odds": over_odds if over_odds and over_odds != 0 else -110.0,
            "under_odds": under_odds if under_odds and under_odds != 0 else -110.0,
            "odds_source": "espn_core_close_proxy" if has_explicit_close else "espn_core_close_proxy_unlabeled",
            "is_closing_proxy": True,
        })

    if not candidates:
        return None
    # Prefer DraftKings / FanDuel / BetMGM / Caesars / ESPN BET with explicit close
    candidates.sort(key=lambda c: (c["odds_source"] != "espn_core_close_proxy", c["ml_home"] is None))
    return candidates[0]


def clean_action_network_game(game: dict[str, Any], sport: str) -> dict[str, Any] | None:
    """Clean one Action Network v2 game dict into closing-proxy odds + per-book quotes."""
    s = sport.lower()
    teams = {t["id"]: t for t in (game.get("teams") or []) if "id" in t}
    hid = game.get("home_team_id")
    aid = game.get("away_team_id")
    if hid not in teams or aid not in teams:
        return None
    home_abbr = norm_team(s, teams[hid].get("abbr") or "")
    away_abbr = norm_team(s, teams[aid].get("abbr") or "")

    markets = game.get("markets") or {}
    per_book: dict[str, dict[str, Any]] = {}

    for bid_str, mdata in markets.items():
        if bid_str == "30":  # Book 30 ('Open') is unreliable per v2_data_research.md
            continue
        book_name = AN_BOOK_NAMES.get(str(bid_str))
        if not book_name:
            continue
        ev = (mdata or {}).get("event") or {}
        bq: dict[str, Any] = {"book": book_name}

        # Moneyline
        for m in ev.get("moneyline") or []:
            if m.get("is_live"):
                continue
            odds = _to_float(m.get("odds"))
            if odds is None or odds == 0:
                continue
            if m.get("side") == "home":
                bq["ml_home"] = odds
            elif m.get("side") == "away":
                bq["ml_away"] = odds

        # Spread / Puck line / Run line
        for m in ev.get("spread") or []:
            if m.get("is_live"):
                continue
            val = _to_float(m.get("value"))
            odds = _to_float(m.get("odds"))
            if val is None or odds is None or odds == 0 or abs(val) >= 40.0:
                continue
            if s in ("mlb", "nhl") and abs(abs(val) - 1.5) > 1e-6:
                continue
            if m.get("side") == "home":
                bq["spread_home"] = val
                bq["spread_home_odds"] = odds
            elif m.get("side") == "away":
                bq["spread_away_odds"] = odds

        # Total
        for m in ev.get("total") or []:
            if m.get("is_live"):
                continue
            val = _to_float(m.get("value"))
            odds = _to_float(m.get("odds"))
            if val is None or odds is None or odds == 0 or val <= 0:
                continue
            if s == "nba" and val < 150:
                continue
            if s == "mlb" and val < 4.5:
                continue
            if m.get("side") == "over":
                bq["total"] = val
                bq["over_odds"] = odds
            elif m.get("side") == "under":
                bq["total"] = bq.get("total", val)
                bq["under_odds"] = odds

        if any(k in bq for k in ("ml_home", "spread_home", "total")):
            per_book[book_name] = bq

    if not per_book:
        return None

    # Primary closing proxy: prefer consensus (15), else DK (68), FD (69), BetRivers (71), BetMGM (75)
    primary = None
    for pref in ("consensus", "draftkings", "fanduel", "betrivers", "betmgm"):
        if pref in per_book:
            primary = per_book[pref]
            break
    assert primary is not None

    return {
        "home_abbr": home_abbr,
        "away_abbr": away_abbr,
        "start_time": game.get("start_time"),
        "ml_home": primary.get("ml_home"),
        "ml_away": primary.get("ml_away"),
        "spread_home": primary.get("spread_home"),
        "spread_home_odds": primary.get("spread_home_odds", -110.0),
        "spread_away_odds": primary.get("spread_away_odds", -110.0),
        "total": primary.get("total"),
        "over_odds": primary.get("over_odds", -110.0),
        "under_odds": primary.get("under_odds", -110.0),
        "provider": primary["book"],
        "per_book": per_book,
        "odds_source": "action_network_close_proxy",
        "is_closing_proxy": True,
    }


def fetch_action_network_dates(sport: str, date_strs: list[str], *, max_workers: int = 6) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Fetch & cache Action Network v2 scoreboards for a list of YYYY-MM-DD dates.

    Returns dict keyed by (YYYY-MM-DD, away_abbr, home_abbr).
    """
    s = sport.lower()
    unique_dates = sorted(set(date_strs))

    def _fetch_one(d_iso: str) -> tuple[str, list[dict[str, Any]]]:
        d_compact = d_iso.replace("-", "")
        cache_path = HIST_CACHE_DIR / f"an_{s}_{d_compact}.json"
        probe_path = PROBES_DIR / "an" / f"{s}_{d_compact}.json"
        for cp in (cache_path, probe_path):
            if cp.exists():
                try:
                    data = json.loads(cp.read_text())
                    return d_iso, data.get("games") or []
                except Exception:
                    pass
        url = AN_V2_URL.format(sport=s)
        for attempt in range(3):
            try:
                r = requests.get(
                    url,
                    params={"date": d_compact, "period": "game"},
                    headers=HEADERS,
                    timeout=20,
                )
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict) and "games" in data:
                        cache_path.write_text(json.dumps(data))
                        return d_iso, data.get("games") or []
            except Exception:
                pass
            time.sleep(0.35 * (attempt + 1))
        return d_iso, []

    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_fetch_one, d) for d in unique_dates]
        for fut in as_completed(futs):
            d_iso, games = fut.result()
            for g in games:
                cleaned = clean_action_network_game(g, s)
                if cleaned:
                    key = (d_iso, cleaned["away_abbr"], cleaned["home_abbr"])
                    out[key] = cleaned
    return out


# ── Sport-Specific Historical Loaders ────────────────────────────────────────

def load_nfl_historical(seasons: tuple[int, ...] = (2025, 2026)) -> dict[str, Any]:
    """Load nflverse games, PBP per season, and weekly injuries per season."""
    games_df = advanced.nflverse_games()
    pbp_by_season: dict[int, pd.DataFrame] = {}
    inj_by_season: dict[int, pd.DataFrame] = {}
    for s in seasons:
        pbp_by_season[s] = advanced.nflverse_pbp(s)
        try:
            inj_by_season[s] = advanced.nflverse_injuries(s)
        except Exception:
            inj_by_season[s] = pd.DataFrame()
    return {
        "games_df": games_df,
        "pbp_by_season": pbp_by_season,
        "inj_by_season": inj_by_season,
    }


def load_nba_historical(seasons: tuple[int, ...] = (2026,), *, neutral: bool = False) -> pd.DataFrame:
    """Load NBA regular-season paired games from sportsdataverse team_game_logs.

    Season key is ending year (2026 = 2025-26, 2027 = 2026-27).
    """
    frames: list[pd.DataFrame] = []
    for yr in seasons:
        dest = HIST_CACHE_DIR / f"nba_team_game_logs_{yr}.csv"
        _download_cached(SDV_NBA_TEAM_LOGS.format(season=yr), dest, timeout=45,
                         max_age_seconds=4*3600 if yr == config.resolve_season_end_year("nba") else None)
        df = pd.read_csv(dest)
        df["season_end"] = yr
        frames.append(df)

    raw = pd.concat(frames, ignore_index=True)
    # Regular season only (avoid preseason/playoffs mixing into regular-season baselines)
    if "season_type" in raw.columns:
        raw = raw[raw["season_type"].astype(str).str.contains("Regular", case=False, na=False)].copy()

    raw["poss"] = (
        pd.to_numeric(raw["fga"], errors="coerce").fillna(0)
        - pd.to_numeric(raw["oreb"], errors="coerce").fillna(0)
        + pd.to_numeric(raw["tov"], errors="coerce").fillna(0)
        + 0.44 * pd.to_numeric(raw["fta"], errors="coerce").fillna(0)
    ).clip(lower=60.0)
    raw["pts"] = pd.to_numeric(raw["pts"], errors="coerce")
    raw["is_home"] = raw["matchup"].astype(str).str.contains(r"vs\.", regex=True)
    raw["abbr"] = raw["team_abbreviation"].astype(str).map(lambda a: norm_team("nba", a))
    raw["game_date"] = raw["game_date"].astype(str).str.slice(0, 10)

    raw["neutral"] = False
    if neutral:   # the league marks both teams "@" at a neutral site, so without this those games are skipped
        lone = ~raw["game_id"].isin(raw.loc[raw["is_home"], "game_id"])
        raw.loc[lone, "neutral"] = True
        raw.loc[lone & ~raw.duplicated("game_id"), "is_home"] = True
    home = raw[raw["is_home"]].copy()
    away = raw[~raw["is_home"]].copy()
    merged = home.merge(
        away,
        on=["game_id", "game_date", "season_end", "neutral"],
        suffixes=("_home", "_away"),
        how="inner",
    )
    merged["pace"] = 0.5 * (merged["poss_home"] + merged["poss_away"])
    merged["home_ortg"] = 100.0 * merged["pts_home"] / merged["pace"]
    merged["away_ortg"] = 100.0 * merged["pts_away"] / merged["pace"]
    merged = merged.sort_values(["game_date", "game_id"]).reset_index(drop=True)
    return merged


def load_nhl_historical(seasons: tuple[int, ...] = (2026,)) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load NHL regular-season schedule + MoneyPuck team game-by-game (cached >= 2024)."""
    sched_frames: list[pd.DataFrame] = []
    for yr in seasons:
        dest = HIST_CACHE_DIR / f"nhl_schedule_{yr}.csv"
        _download_cached(SDV_NHL_SCHEDULE.format(season=yr), dest, timeout=45,
                         max_age_seconds=4*3600 if yr == config.resolve_season_end_year("nhl") else None)
        df = pd.read_csv(dest)
        df["season_end"] = yr
        sched_frames.append(df)
    sched = pd.concat(sched_frames, ignore_index=True)
    # Regular season (game_type == 2) and completed games
    if "game_type" in sched.columns:
        gt = sched["game_type"].astype(str).str.upper()
        sched = sched[gt.isin(["2", "R", "REG", "REGULAR"])].copy()
    sched = sched[sched["home_score"].notna() & sched["away_score"].notna()].copy()
    sched["home_abbr"] = sched["home_team_abbr"].astype(str).map(lambda a: norm_team("nhl", a))
    sched["away_abbr"] = sched["away_team_abbr"].astype(str).map(lambda a: norm_team("nhl", a))
    sched["game_date"] = sched["game_date"].astype(str).str.slice(0, 10)
    sched = sched.sort_values(["game_date", "game_id"]).reset_index(drop=True)

    # MoneyPuck all_teams.csv filtered & cached to seasons >= 2024 (fast on reruns)
    mp_filtered = HIST_CACHE_DIR / "moneypuck_all_teams_2024plus.csv"
    if not mp_filtered.exists():
        raw_mp = HIST_CACHE_DIR / "moneypuck_all_teams_raw.csv"
        _download_cached(MONEYPUCK_ALL_TEAMS, raw_mp, timeout=120)
        keep_cols = [
            "team", "season", "gameId", "opposingTeam", "home_or_away", "gameDate",
            "situation", "iceTime", "xGoalsFor", "xGoalsAgainst",
            "flurryScoreVenueAdjustedxGoalsFor", "flurryScoreVenueAdjustedxGoalsAgainst",
            "goalsFor", "goalsAgainst",
        ]
        chunks = []
        for chunk in pd.read_csv(raw_mp, usecols=lambda c: c in keep_cols, chunksize=100_000):
            sub = chunk[(chunk["season"] >= 2024) & (chunk["situation"].isin(["5on5", "5on4", "4on5", "all"]))]
            if not sub.empty:
                chunks.append(sub)
        mp_df = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame(columns=keep_cols)
        mp_df.to_csv(mp_filtered, index=False)
        # Remove huge raw file after filtering so disk stays clean
        try:
            raw_mp.unlink()
        except OSError:
            pass
    else:
        mp_df = pd.read_csv(mp_filtered)

    # Normalize MoneyPuck gameDate (YYYYMMDD int) -> YYYY-MM-DD
    mp_df["game_date"] = mp_df["gameDate"].astype(str).str.replace(r"^(\d{4})(\d{2})(\d{2})$", r"\1-\2-\3", regex=True)
    mp_df["team_norm"] = mp_df["team"].astype(str).map(lambda a: norm_team("nhl", a))
    return sched, mp_df


def load_mlb_historical(seasons: tuple[int, ...] = (2026,)) -> pd.DataFrame:
    """Load MLB regular-season completed games from statsapi.mlb.com (cached)."""
    rows: list[dict[str, Any]] = []
    for yr in seasons:
        teams_path = HIST_CACHE_DIR / f"mlb_teams_{yr}.json"
        _download_cached(MLB_TEAMS_URL, teams_path, params={"sportId": 1, "season": yr}, timeout=30)
        teams_data = json.loads(teams_path.read_text())
        id_to_abbr: dict[int, str] = {}
        id_to_venue: dict[int, int] = {}
        for t in teams_data.get("teams") or []:
            id_to_abbr[int(t["id"])] = norm_team("mlb", t.get("abbreviation") or "")
            if isinstance((t.get("venue") or {}).get("id"), int):
                id_to_venue[int(t["id"])] = t["venue"]["id"]

        sched_path = HIST_CACHE_DIR / f"mlb_schedule_{yr}.json"
        _download_cached(
            MLB_SCHEDULE_URL,
            sched_path,
            params={"sportId": 1, "season": yr, "gameType": "R"},
            timeout=60, max_age_seconds=4*3600 if yr == config.resolve_season("mlb") else None,
        )
        sched_data = json.loads(sched_path.read_text())
        for dblk in sched_data.get("dates") or []:
            gdate = str(dblk.get("date") or "")[:10]
            for g in dblk.get("games") or []:
                st = (g.get("status") or {}).get("abstractGameState", "")
                if st != "Final":
                    continue
                ht = (g.get("teams") or {}).get("home") or {}
                at = (g.get("teams") or {}).get("away") or {}
                h_sc = ht.get("score")
                a_sc = at.get("score")
                if h_sc is None or a_sc is None:
                    continue
                hid = int((ht.get("team") or {}).get("id", 0))
                aid = int((at.get("team") or {}).get("id", 0))
                h_ab = id_to_abbr.get(hid, "")
                a_ab = id_to_abbr.get(aid, "")
                if not h_ab or not a_ab:
                    continue
                rows.append({
                    "game_id": str(g.get("gamePk")),
                    "season": yr,
                    "game_date": gdate,
                    "game_datetime": str(g.get("gameDate") or ""),
                    "home_park_verified": hid in id_to_venue and (g.get("venue") or {}).get("id") == id_to_venue[hid],
                    "home_abbr": h_ab,
                    "away_abbr": a_ab,
                    "home_score": int(h_sc),
                    "away_score": int(a_sc),
                })

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.drop_duplicates(subset=["game_id"]).sort_values(["game_date", "game_datetime", "game_id"]).reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# V2.5 Priority 7 & 4: Multi-Season Chronological Loaders & Exact UTC Start Times
# ---------------------------------------------------------------------------
SDV_ESPN_NBA_SCHED = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "espn_nba_schedules/nba_schedule_{season}.csv"
)


def _parse_utc_iso(ts: Any) -> datetime | None:
    if ts is None or (isinstance(ts, float) and pd.isna(ts)):
        return None
    s = str(ts).strip()
    if not s or s.lower() == "nan":
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def fetch_action_network_games_by_date(
    sport: str,
    date_strs: list[str],
    *,
    max_workers: int = 6,
) -> dict[str, list[dict[str, Any]]]:
    """Fetch Action Network v2 games preserving ALL games per date (including doubleheaders)."""
    s = sport.lower()
    unique_dates = sorted(set(date_strs))

    def _load_one(d_iso: str) -> tuple[str, list[dict[str, Any]]]:
        d_compact = d_iso.replace("-", "")
        cache_path = HIST_CACHE_DIR / f"an_{s}_{d_compact}.json"
        probe_path = PROBES_DIR / "an" / f"{s}_{d_compact}.json"
        for cp in (cache_path, probe_path):
            if cp.exists():
                try:
                    data = json.loads(cp.read_text())
                    return d_iso, data.get("games") or []
                except Exception:
                    pass
        url = AN_V2_URL.format(sport=s)
        for attempt in range(3):
            try:
                r = requests.get(url, params={"date": d_compact, "period": "game"}, headers=HEADERS, timeout=20)
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict) and "games" in data:
                        cache_path.write_text(json.dumps(data))
                        return d_iso, data.get("games") or []
            except Exception:
                pass
            time.sleep(0.35 * (attempt + 1))
        return d_iso, []

    out: dict[str, list[dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_load_one, d) for d in unique_dates]
        for fut in as_completed(futs):
            d_iso, games = fut.result()
            cleaned_list = []
            for g in games:
                cleaned = clean_action_network_game(g, s)
                if cleaned:
                    cleaned["an_game_id"] = g.get("id")
                    cleaned["start_time"] = g.get("start_time")
                    cleaned_list.append(cleaned)
            out[d_iso] = cleaned_list
    return out


def match_mlb_an_odds(
    mlb_df: pd.DataFrame,
    an_by_date: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Join Action Network odds to MLB games strictly by gamePk using (ET date, away, home) + nearest start time.

    Handles split (S) and traditional (Y) doubleheaders per v25_multiseason_data_spec.md §2.4:
      - Never collides on (date, away, home).
      - For traditional DH game 2 (startTimeTBD=True), assigns the later AN candidate and adopts
        its realistic start time rather than the statsapi +5min placeholder.
    """
    matched: dict[str, dict[str, Any]] = {}
    # Group MLB games by (game_date, away_abbr, home_abbr)
    for (gdate, away, home), grp in mlb_df.groupby(["game_date", "away_abbr", "home_abbr"]):
        cands = [
            c for c in an_by_date.get(str(gdate), [])
            if c.get("away_abbr") == away and c.get("home_abbr") == home
        ]
        if not cands:
            continue
        grp_sorted = grp.sort_values(["game_number", "scheduled_start_utc"]).reset_index(drop=True)
        cands_sorted = sorted(cands, key=lambda c: str(c.get("start_time") or ""))

        if len(grp_sorted) == 1 and len(cands_sorted) == 1:
            matched[str(grp_sorted.iloc[0]["game_id"])] = cands_sorted[0]
            continue

        # Doubleheader or multiple candidates: match greedily by nearest start time or game_number order for TBD Y-DH
        used: set[int] = set()
        has_tbd = bool(grp_sorted["start_time_tbd"].any()) if "start_time_tbd" in grp_sorted.columns else False
        if has_tbd and len(grp_sorted) == len(cands_sorted):
            for idx, row in grp_sorted.iterrows():
                matched[str(row["game_id"])] = cands_sorted[idx]
            continue

        for _, row in grp_sorted.iterrows():
            dt_row = _parse_utc_iso(row.get("scheduled_start_utc"))
            best_i = None
            best_diff = float("inf")
            tie = False
            for ci, c in enumerate(cands_sorted):
                if ci in used:
                    continue
                dt_c = _parse_utc_iso(c.get("start_time"))
                if dt_row is None or dt_c is None:
                    diff = 0.0
                else:
                    diff = abs((dt_row - dt_c).total_seconds())
                if diff < best_diff - 1.0:
                    best_diff = diff
                    best_i = ci
                    tie = False
                elif abs(diff - best_diff) <= 1.0:
                    tie = True
            if best_i is not None and not tie:
                used.add(best_i)
                matched[str(row["game_id"])] = cands_sorted[best_i]
    return matched


def assign_v25_splits(df: pd.DataFrame, sport: str) -> pd.DataFrame:
    """Assign strictly chronological, zero-overlap V2.5 splits (v25_multiseason_data_spec.md §1.3).

    Splits:
      - train, tune, calib (all strictly before consumed_dev_val)
      - consumed_dev_val (already used in V2.1-V2.3; never scored as untouched test)
      - untouched_test (strictly after consumed_dev_val; scored ONCE after freeze)
      - historical_holdout_not_prospective (NFL 2025 W16-18 + playoffs only; honestly labeled)
    """
    s = sport.lower()
    out = df.copy()
    splits: list[str] = []
    consumed: list[bool] = []

    for _, r in out.iterrows():
        gd = str(r["game_date"])[:10]
        sp = "other"
        cons = False
        if s == "nba":
            if "2021-10-01" <= gd <= "2023-06-30":
                sp = "train"
            elif "2023-10-01" <= gd <= "2025-06-30":
                sp = "tune"
            elif "2025-10-01" <= gd <= "2025-12-31":
                sp = "calib"
            elif "2026-01-01" <= gd <= "2026-03-15":
                sp = "consumed_dev_val"
                cons = True
            elif gd >= "2026-03-16":
                sp = "untouched_test"
        elif s == "nhl":
            if "2021-10-01" <= gd <= "2023-06-30":
                sp = "train"
            elif "2023-10-01" <= gd <= "2025-06-30":
                sp = "tune"
            elif "2025-10-01" <= gd <= "2025-12-31":
                sp = "calib"
            elif "2026-01-01" <= gd <= "2026-03-15":
                sp = "consumed_dev_val"
                cons = True
            elif gd >= "2026-03-16":
                sp = "untouched_test"
        elif s == "mlb":
            if "2021-03-01" <= gd <= "2023-11-30":
                sp = "train"
            elif "2024-03-01" <= gd <= "2025-11-30":
                sp = "tune"
            elif "2026-03-01" <= gd <= "2026-05-31":
                sp = "calib"
            elif "2026-06-01" <= gd <= "2026-08-15":
                sp = "consumed_dev_val"
                cons = True
            elif gd >= "2026-08-16":
                sp = "untouched_test"
        elif s == "nfl":
            yr = int(r["season"])
            wk = int(r["week"])
            gt = str(r.get("game_type", "REG")).upper()
            if yr in (2019, 2020, 2021):
                sp = "train"
            elif yr in (2022, 2023):
                sp = "tune"
            elif yr == 2024:
                sp = "calib"
            elif yr == 2025:
                if gt == "REG" and wk <= 4:
                    sp = "consumed_warmup"
                    cons = True
                elif gt == "REG" and 5 <= wk <= 15:
                    sp = "consumed_dev_val"
                    cons = True
                else:
                    sp = "historical_holdout_not_prospective"
            elif yr == 2026:
                if gt == "REG" and wk <= 4:
                    sp = "consumed_warmup"
                    cons = True
                elif gt == "REG" and 5 <= wk <= 15:
                    sp = "consumed_dev_val"
                    cons = True
                else:
                    sp = "untouched_test"
        splits.append(sp)
        consumed.append(cons)

    out["split"] = splits
    out["consumed_dev_val"] = consumed

    # Assert strict chronological zero-overlap between train/tune/calib and untouched_test
    pre_dates = out[out["split"].isin(["train", "tune", "calib"])]["game_date"]
    dev_dates = out[out["split"] == "consumed_dev_val"]["game_date"]
    test_dates = out[out["split"] == "untouched_test"]["game_date"]
    if not pre_dates.empty and not test_dates.empty:
        assert str(pre_dates.max()) < str(test_dates.min()), (
            f"Split overlap in {s}: pre max {pre_dates.max()} >= test min {test_dates.min()}"
        )
    if not dev_dates.empty and not test_dates.empty:
        assert str(dev_dates.max()) < str(test_dates.min()), (
            f"Dev/test overlap in {s}: dev max {dev_dates.max()} >= test min {test_dates.min()}"
        )
    return out


def load_multiseason_nfl(
    seasons: tuple[int, ...] = (2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026),
) -> pd.DataFrame:
    """Load multi-season NFL games with exact ET->UTC scheduled kickoffs and V2.5 splits."""
    probe_csv = PROBES_DIR / "games.csv"
    if probe_csv.exists() and probe_csv.stat().st_size > 1000:
        df = pd.read_csv(probe_csv)
    else:
        df = advanced.nflverse_games()
    df = df[df["season"].isin(seasons)].copy()
    df = df[df["home_score"].notna() & df["away_score"].notna()].copy()
    df["home_abbr"] = df["home_team"].astype(str).map(lambda a: norm_team("nfl", a))
    df["away_abbr"] = df["away_team"].astype(str).map(lambda a: norm_team("nfl", a))
    df["game_date"] = df["gameday"].astype(str).str.slice(0, 10)

    starts = []
    for _, r in df.iterrows():
        gd = str(r["gameday"])[:10]
        gt = str(r.get("gametime") or "13:00").strip()[:5]
        try:
            dt_et = datetime.strptime(f"{gd} {gt}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
            starts.append(dt_et.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
        except ValueError:
            starts.append(f"{gd}T18:00:00Z")
    df["scheduled_start_utc"] = starts
    df["start_time_source"] = "nflverse_et"
    df["start_time_verified"] = True
    df["as_of_verified"] = False  # nflverse games.csv odds are closing lines without capture timestamps
    df = df.sort_values(["scheduled_start_utc", "game_id"]).reset_index(drop=True)
    return assign_v25_splits(df, "nfl")


def load_multiseason_nba(
    seasons: tuple[int, ...] = (2022, 2023, 2024, 2025, 2026, 2027),
    *,
    include_playoffs: bool = True,
) -> pd.DataFrame:
    """Load multi-season NBA games with ESPN UTC tip times and V2.5 splits."""
    frames: list[pd.DataFrame] = []
    sched_map: dict[tuple[str, str, str], str] = {}

    for yr in seasons:
        p_tgl = PROBES_DIR / f"nba_tgl_{yr}.csv"
        c_tgl = HIST_CACHE_DIR / f"nba_team_game_logs_{yr}.csv"
        src = p_tgl if (p_tgl.exists() and p_tgl.stat().st_size > 1000) else _download_cached(SDV_NBA_TEAM_LOGS.format(season=yr), c_tgl, timeout=45)
        df = pd.read_csv(src)
        df["season_end"] = yr
        frames.append(df)

        p_sch = PROBES_DIR / f"espn_nba_sched_{yr}.csv"
        c_sch = HIST_CACHE_DIR / f"espn_nba_sched_{yr}.csv"
        if p_sch.exists() and p_sch.stat().st_size > 1000:
            sch_path = p_sch
        elif c_sch.exists() and c_sch.stat().st_size > 1000:
            sch_path = c_sch
        else:
            try:
                sch_path = _download_cached(SDV_ESPN_NBA_SCHED.format(season=yr), c_sch, timeout=45)
            except Exception:
                sch_path = None
        if sch_path is not None:
            try:
                sdf = pd.read_csv(sch_path, usecols=["game_date", "date", "home_abbreviation", "away_abbreviation"])
                for _, sr in sdf.iterrows():
                    k = (
                        str(sr["game_date"])[:10],
                        norm_team("nba", str(sr["away_abbreviation"])),
                        norm_team("nba", str(sr["home_abbreviation"])),
                    )
                    sched_map[k] = str(sr["date"])
            except Exception:
                pass

    raw = pd.concat(frames, ignore_index=True)
    if "season_type" in raw.columns:
        st = raw["season_type"].astype(str).str.lower()
        if include_playoffs:
            raw = raw[st.str.contains("regular|playoff", regex=True, na=False)].copy()
        else:
            raw = raw[st.str.contains("regular", na=False)].copy()
        raw["is_playoff"] = raw["season_type"].astype(str).str.lower().str.contains("playoff", na=False)
    else:
        raw["is_playoff"] = False

    raw["poss"] = (
        pd.to_numeric(raw["fga"], errors="coerce").fillna(0)
        - pd.to_numeric(raw["oreb"], errors="coerce").fillna(0)
        + pd.to_numeric(raw["tov"], errors="coerce").fillna(0)
        + 0.44 * pd.to_numeric(raw["fta"], errors="coerce").fillna(0)
    ).clip(lower=60.0)
    raw["pts"] = pd.to_numeric(raw["pts"], errors="coerce")
    raw["is_home"] = raw["matchup"].astype(str).str.contains(r"vs\.", regex=True)
    raw["abbr"] = raw["team_abbreviation"].astype(str).map(lambda a: norm_team("nba", a))
    raw["game_date"] = raw["game_date"].astype(str).str.slice(0, 10)

    home = raw[raw["is_home"]].copy()
    away = raw[~raw["is_home"]].copy()
    merged = home.merge(
        away,
        on=["game_id", "game_date", "season_end", "is_playoff"],
        suffixes=("_home", "_away"),
        how="inner",
    )
    merged["pace"] = 0.5 * (merged["poss_home"] + merged["poss_away"])
    merged["home_ortg"] = 100.0 * merged["pts_home"] / merged["pace"]
    merged["away_ortg"] = 100.0 * merged["pts_away"] / merged["pace"]

    starts, srcs, ver = [], [], []
    for _, r in merged.iterrows():
        k = (str(r["game_date"]), str(r["abbr_away"]), str(r["abbr_home"]))
        ts = sched_map.get(k)
        if ts:
            starts.append(ts)
            srcs.append("espn_nba_schedule")
            ver.append(True)
        else:
            starts.append(f"{r['game_date']}T23:30:00Z")
            srcs.append("fallback_date")
            ver.append(False)
    merged["scheduled_start_utc"] = starts
    merged["start_time_source"] = srcs
    merged["start_time_verified"] = ver
    merged["as_of_verified"] = False
    merged = merged.sort_values(["scheduled_start_utc", "game_id"]).reset_index(drop=True)
    return assign_v25_splits(merged, "nba")


def load_multiseason_nhl(
    seasons: tuple[int, ...] = (2022, 2023, 2024, 2025, 2026, 2027),
    *,
    include_playoffs: bool = True,
) -> pd.DataFrame:
    """Load multi-season NHL games, deriving ET game_date from UTC game_time (fixes playoff UTC date trap)."""
    frames: list[pd.DataFrame] = []
    for yr in seasons:
        p_sch = PROBES_DIR / f"nhl_sched_{yr}.csv"
        c_sch = HIST_CACHE_DIR / f"nhl_schedule_{yr}.csv"
        src = p_sch if (p_sch.exists() and p_sch.stat().st_size > 1000) else _download_cached(SDV_NHL_SCHEDULE.format(season=yr), c_sch, timeout=45)
        df = pd.read_csv(src)
        df["season_end"] = yr
        frames.append(df)
    sched = pd.concat(frames, ignore_index=True)
    if "game_type" in sched.columns:
        gt = sched["game_type"].astype(str).str.upper()
        keep = ["2", "R", "REG", "REGULAR", "3", "P", "POST", "PLAYOFF"] if include_playoffs else ["2", "R", "REG", "REGULAR"]
        sched = sched[gt.isin(keep)].copy()
        sched["is_playoff"] = gt.isin(["3", "P", "POST", "PLAYOFF"])
    else:
        sched["is_playoff"] = False
    sched = sched[sched["home_score"].notna() & sched["away_score"].notna()].copy()
    sched["home_abbr"] = sched["home_team_abbr"].astype(str).map(lambda a: norm_team("nhl", a))
    sched["away_abbr"] = sched["away_team_abbr"].astype(str).map(lambda a: norm_team("nhl", a))

    # Derive ET date from UTC game_time (v25_multiseason_data_spec.md §2.3 playoff UTC date trap!)
    et_dates, starts = [], []
    for _, r in sched.iterrows():
        dt = _parse_utc_iso(r.get("game_time"))
        if dt is not None:
            starts.append(dt.isoformat().replace("+00:00", "Z"))
            et_dates.append(dt.astimezone(ET).strftime("%Y-%m-%d"))
        else:
            gd = str(r.get("game_date", ""))[:10]
            starts.append(f"{gd}T23:00:00Z")
            et_dates.append(gd)
    sched["scheduled_start_utc"] = starts
    sched["game_date"] = et_dates
    sched["start_time_source"] = "sdv_nhl_utc"
    sched["start_time_verified"] = True
    sched["as_of_verified"] = False
    sched = sched.drop_duplicates(subset=["game_id"]).sort_values(["scheduled_start_utc", "game_id"]).reset_index(drop=True)
    return assign_v25_splits(sched, "nhl")


def load_multiseason_mlb(
    seasons: tuple[int, ...] = (2021, 2022, 2023, 2024, 2025, 2026),
    *,
    include_playoffs: bool = True,
) -> pd.DataFrame:
    """Load multi-season MLB games strictly keyed by official gamePk with postponed guard & DH metadata."""
    teams_path = HIST_CACHE_DIR / "mlb_teams.json"
    _download_cached(MLB_TEAMS_URL, teams_path, params={"sportId": 1}, timeout=30)
    id_to_abbr: dict[int, str] = {}
    for t in json.loads(teams_path.read_text()).get("teams") or []:
        tid = t.get("id")
        ab = t.get("abbreviation")
        if tid and ab:
            id_to_abbr[int(tid)] = norm_team("mlb", ab)

    rows: list[dict[str, Any]] = []
    for yr in seasons:
        p_sch = PROBES_DIR / f"mlb_sched_{yr}.json"
        c_sch = HIST_CACHE_DIR / f"mlb_schedule_{yr}.json"
        if p_sch.exists() and p_sch.stat().st_size > 1000:
            sched_path = p_sch
        else:
            gtypes = "R,F,D,L,W" if include_playoffs else "R"
            sched_path = _download_cached(
                MLB_SCHEDULE_URL, c_sch,
                params={"sportId": 1, "season": yr, "gameType": gtypes, "hydrate": "probablePitcher,linescore"},
                timeout=60,
            )
        data = json.loads(sched_path.read_text())
        for dblk in data.get("dates") or []:
            for g in dblk.get("games") or []:
                st = g.get("status") or {}
                dstate = str(st.get("detailedState") or "")
                # Guard: MLB StatsAPI sets abstractGameState="Final" on Postponed games!
                if dstate in ("Postponed", "Cancelled", "Suspended") or st.get("abstractGameState") != "Final":
                    continue
                gtype = str(g.get("gameType") or "R")
                if not include_playoffs and gtype != "R":
                    continue
                if gtype not in ("R", "F", "D", "L", "W"):
                    continue
                teams = g.get("teams") or {}
                h = teams.get("home") or {}
                a = teams.get("away") or {}
                hs, as_ = h.get("score"), a.get("score")
                if hs is None or as_ is None:
                    continue
                hid = (h.get("team") or {}).get("id")
                aid = (a.get("team") or {}).get("id")
                h_ab = id_to_abbr.get(int(hid), "") if hid else ""
                a_ab = id_to_abbr.get(int(aid), "") if aid else ""
                if not h_ab or not a_ab:
                    continue
                gdate_utc = str(g.get("gameDate") or "")
                off_date = str(g.get("officialDate") or dblk.get("date") or "")[:10]
                dh = str(g.get("doubleHeader") or "N")
                gnum = int(g.get("gameNumber") or 1)
                tbd = bool(st.get("startTimeTBD", False))
                rows.append({
                    "game_id": str(g.get("gamePk")),
                    "game_pk": int(g.get("gamePk")),
                    "season": yr,
                    "game_type": gtype,
                    "is_playoff": gtype != "R",
                    "game_date": off_date,
                    "scheduled_start_utc": gdate_utc,
                    "double_header": dh,
                    "game_number": gnum,
                    "start_time_tbd": tbd,
                    "start_time_source": "mlb_statsapi_placeholder_tbd" if tbd else "mlb_statsapi",
                    "start_time_verified": not tbd,
                    "as_of_verified": False,
                    "home_abbr": h_ab,
                    "away_abbr": a_ab,
                    "home_score": int(hs),
                    "away_score": int(as_),
                    "home_pitcher_id": (h.get("probablePitcher") or {}).get("id"),
                    "away_pitcher_id": (a.get("probablePitcher") or {}).get("id"),
                })

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.drop_duplicates(subset=["game_id"]).sort_values(["scheduled_start_utc", "game_id"]).reset_index(drop=True)
        df = assign_v25_splits(df, "mlb")
    return df

