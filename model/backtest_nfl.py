#!/usr/bin/env python3
"""Strictly walk-forward 2026 NFL Backtest (Weeks 5-15) — V2.0 hardened.

Protocol (quant_spec.md Section 5 + V2_DIRECTIVE.md Section 2):
  - For each week w in start_week..end_week, build NFLEngine ratings using ONLY
    play-by-play & games from weeks < w.
  - Uses each game's real kickoff timestamp parsed from nflverse (gameday + gametime ET -> UTC),
    NEVER a fixed hardcoded timestamp.
  - Reconstructs pre-game weekly injury reports strictly from nflverse_injuries(season)
    filtered to week == w (report_status in Out/Doubtful/Questionable) with persistent gsis_id.
  - Weather leakage safeguard: by default (use_observed_weather=False), does NOT feed
    post-game observed weather from nflverse games.csv into predictions (only static dome/indoor
    metadata is known pre-game without archived forecasts). Pass use_observed_weather=True
    explicitly for sensitivity comparison.
  - Closing lines from nflverse games.csv are used STRICTLY as a benchmark, never in training.
  - Reports explicit per-market sample sizes (n_games_total, n_games_ml, n_games_ml_ties_excluded,
    n_games_spread, n_games_total_ou) so ML vs ATS/OU counts never silently diverge.
"""
from __future__ import annotations

import argparse
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

import config
from data import advanced
from data.types import Game, TeamSide
from markets.odds import devig_two_way
from models.base import GameContext
from models.distributions import clip_prob
from models.nfl import NFLEngine

ET = ZoneInfo(config.LOCAL_TZ)


def brier(probs: list[float], ys: list[float]) -> float:
    return sum((p - y) ** 2 for p, y in zip(probs, ys)) / max(len(ys), 1)


def log_loss(probs: list[float], ys: list[float]) -> float:
    s = 0.0
    for p, y in zip(probs, ys):
        pc = clip_prob(p)
        s += -(y * math.log(pc) + (1.0 - y) * math.log(1.0 - pc))
    return s / max(len(ys), 1)


def ece_10bin(probs: list[float], ys: list[float]) -> float:
    n = len(ys)
    if not n:
        return 0.0
    total = 0.0
    for b in range(10):
        lo, hi = b / 10.0, (b + 1) / 10.0
        idx = [i for i, p in enumerate(probs) if (lo <= p < hi) or (b == 9 and p == 1.0)]
        if not idx:
            continue
        avg_p = sum(probs[i] for i in idx) / len(idx)
        avg_y = sum(ys[i] for i in idx) / len(idx)
        total += (len(idx) / n) * abs(avg_p - avg_y)
    return total


def parse_nflverse_kickoff_utc(gameday: object, gametime: object) -> datetime:
    """Convert nflverse gameday (YYYY-MM-DD) + gametime (HH:MM ET) into UTC datetime."""
    day_s = str(gameday or "").strip()
    time_s = str(gametime or "13:00").strip()
    if not time_s or time_s.lower() == "nan":
        time_s = "13:00"
    dt_local = datetime.strptime(f"{day_s} {time_s}", "%Y-%m-%d %H:%M").replace(tzinfo=ET)
    return dt_local.astimezone(timezone.utc)


def build_weekly_injuries(inj_df: pd.DataFrame | None, week: int) -> dict[str, list[dict]]:
    """Build pre-game injury dicts keyed by ESPN team abbr strictly for week == w."""
    if inj_df is None or inj_df.empty:
        return {}
    sub = inj_df[(inj_df["week"] == week) & (inj_df["report_status"].notna())]
    out: dict[str, list[dict]] = {}
    for _, r in sub.iterrows():
        status = str(r.get("report_status") or "").strip()
        if status not in ("Out", "Doubtful", "Questionable"):
            continue
        t_nf = str(r.get("team") or "").upper()
        t_espn = config.NFLVERSE_TO_ESPN.get(t_nf, t_nf)
        gsis = str(r.get("gsis_id") or "").strip()
        out.setdefault(t_espn, []).append({
            "player_id": f"gsis:{gsis}" if gsis else None,
            "player": str(r.get("full_name") or ""),
            "position": str(r.get("position") or ""),
            "status": status,
            "detail": str(r.get("report_primary_injury") or ""),
            "source": "nflverse_weekly_injury_report",
        })
    return out


def run_backtest(
    start_week: int = 5,
    end_week: int = 15,
    *,
    season: int = 2026,
    use_historical_injuries: bool = True,
    use_observed_weather: bool = False,
) -> dict:
    pbp = advanced.nflverse_pbp(season)
    games_all = advanced.nflverse_games()
    g_season = games_all[(games_all["season"] == season) & (games_all["home_score"].notna())].copy()

    inj_df = None
    inj_loaded = False
    if use_historical_injuries:
        try:
            inj_df = advanced.nflverse_injuries(season)
            inj_loaded = not inj_df.empty
        except Exception:
            inj_df = None
            inj_loaded = False

    n_games_total = 0
    n_ties = 0
    n_spread = 0
    n_total_ou = 0
    ml_probs, mkt_ml_probs, ml_ys = [], [], []
    spread_errs_actual, spread_errs_close = [], []
    ats_w = ats_l = ats_p = 0
    ats15_w = ats15_l = ats15_p = 0
    ou_w = ou_l = ou_p = 0
    ou20_w = ou20_l = ou20_p = 0

    for w in range(start_week, end_week + 1):
        eng = NFLEngine(season=season, max_week=w - 1, pbp_df=pbp, games_df=g_season)
        wk_inj = build_weekly_injuries(inj_df, w) if inj_loaded else {}
        wk_games = g_season[g_season["week"] == w]
        for _, row in wk_games.iterrows():
            h_nf = str(row["home_team"])
            a_nf = str(row["away_team"])
            h_espn = config.NFLVERSE_TO_ESPN.get(h_nf, h_nf)
            a_espn = config.NFLVERSE_TO_ESPN.get(a_nf, a_nf)
            close_sp_home = -float(row["spread_line"]) if pd.notna(row.get("spread_line")) else None
            close_tot = float(row["total_line"]) if pd.notna(row.get("total_line")) else None
            ml_h = int(row["home_moneyline"]) if pd.notna(row.get("home_moneyline")) else None
            ml_a = int(row["away_moneyline"]) if pd.notna(row.get("away_moneyline")) else None

            roof = str(row.get("roof") or "outdoors").lower()
            wx = None
            if roof in ("dome", "closed"):
                wx = {"roof": "dome", "indoor": True}
            elif use_observed_weather and (pd.notna(row.get("temp")) or pd.notna(row.get("wind"))):
                wx = {
                    "roof": "open", "indoor": False,
                    "temperature_2m": float(row["temp"]) if pd.notna(row.get("temp")) else 60.0,
                    "wind_speed_10m": float(row["wind"]) if pd.notna(row.get("wind")) else 5.0,
                    "precipitation": 0.0, "precipitation_probability": 0.0, "snowfall": 0.0,
                }

            start_utc = parse_nflverse_kickoff_utc(row.get("gameday"), row.get("gametime"))
            g = Game(
                sport="nfl", event_id=str(row["game_id"]),
                start_utc=start_utc,
                home=TeamSide(h_espn, h_espn, h_espn),
                away=TeamSide(a_espn, a_espn, a_espn),
                status="STATUS_FINAL",
                neutral_site=(str(row.get("location") or "").lower() == "neutral"),
                week=int(w),
            )
            game_inj = {
                h_espn: wk_inj.get(h_espn, []),
                a_espn: wk_inj.get(a_espn, []),
            } if inj_loaded else {}
            ctx = GameContext(injuries=game_inj, weather=wx)
            if not use_observed_weather and roof not in ("dome", "closed"):
                ctx.data_quality.mark_fallback("no_archived_pregame_weather_forecast", 0.95)
            if not inj_loaded:
                ctx.data_quality.mark_missing("historical_injuries", 0.85)

            proj = eng.project(g, ctx)
            if not proj.is_ready:
                continue

            n_games_total += 1
            act_margin = float(row["home_score"]) - float(row["away_score"])
            act_total = float(row["home_score"]) + float(row["away_score"])

            # Moneyline evaluation (exclude ties per quant_defaults.json brier_exclude_pushes=True)
            if act_margin == 0:
                n_ties += 1
            elif ml_h is not None and ml_a is not None:
                y = 1.0 if act_margin > 0 else 0.0
                mkt_p, _ = devig_two_way(ml_h, ml_a, "power")
                ml_probs.append(proj.home_win_prob)
                mkt_ml_probs.append(mkt_p)
                ml_ys.append(y)

            # Spread evaluation
            if close_sp_home is not None:
                n_spread += 1
                mkt_margin = -close_sp_home
                spread_errs_actual.append(abs(proj.proj_margin_home - act_margin))
                spread_errs_close.append(abs(proj.proj_margin_home - mkt_margin))
                diff = proj.proj_margin_home - mkt_margin
                if abs(diff) > 1e-6:
                    pick_home = diff > 0
                    res = act_margin + close_sp_home
                    if abs(res) < 1e-9:
                        ats_p += 1
                        if abs(diff) >= 1.5:
                            ats15_p += 1
                    else:
                        won = (res > 0) if pick_home else (res < 0)
                        if won:
                            ats_w += 1
                            if abs(diff) >= 1.5:
                                ats15_w += 1
                        else:
                            ats_l += 1
                            if abs(diff) >= 1.5:
                                ats15_l += 1

            # Total evaluation
            if close_tot is not None:
                n_total_ou += 1
                tdiff = proj.proj_total - close_tot
                if abs(tdiff) > 1e-6:
                    pick_over = tdiff > 0
                    tres = act_total - close_tot
                    if abs(tres) < 1e-9:
                        ou_p += 1
                        if abs(tdiff) >= 2.0:
                            ou20_p += 1
                    else:
                        won = (tres > 0) if pick_over else (tres < 0)
                        if won:
                            ou_w += 1
                            if abs(tdiff) >= 2.0:
                                ou20_w += 1
                        else:
                            ou_l += 1
                            if abs(tdiff) >= 2.0:
                                ou20_l += 1

    base_rate = sum(ml_ys) / max(len(ml_ys), 1)
    b_model = brier(ml_probs, ml_ys)
    b_close = brier(mkt_ml_probs, ml_ys)
    b_base = brier([base_rate] * len(ml_ys), ml_ys)
    ll_model = log_loss(ml_probs, ml_ys)
    ll_close = log_loss(mkt_ml_probs, ml_ys)
    ece = ece_10bin(ml_probs, ml_ys)

    return {
        "season": season,
        "weeks": f"{start_week}-{end_week}",
        "weather_mode": "observed_sensitivity" if use_observed_weather else "pregame_strict_no_observed_wx",
        "historical_injuries": "nflverse_weekly" if inj_loaded else "none",
        "n_games_total": n_games_total,
        "n_games_ml": len(ml_ys),
        "n_games_ml_ties_excluded": n_ties,
        "n_games_spread": n_spread,
        "n_games_total_ou": n_total_ou,
        "brier_model": round(b_model, 4),
        "brier_close": round(b_close, 4),
        "brier_base": round(b_base, 4),
        "bss_vs_base": round(1.0 - b_model / b_base, 4),
        "bss_vs_close": round(1.0 - b_model / b_close, 4),
        "logloss_model": round(ll_model, 4),
        "logloss_close": round(ll_close, 4),
        "ece_10bin": round(ece, 4),
        "mae_vs_close_spread": round(sum(spread_errs_close) / max(len(spread_errs_close), 1), 2),
        "mae_vs_actual_margin": round(sum(spread_errs_actual) / max(len(spread_errs_actual), 1), 2),
        "ats_all": f"{ats_w}-{ats_l}-{ats_p} ({ats_w / max(ats_w + ats_l, 1):.1%})",
        "ats_edge_1_5": f"{ats15_w}-{ats15_l}-{ats15_p} ({ats15_w / max(ats15_w + ats15_l, 1):.1%})",
        "ou_all": f"{ou_w}-{ou_l}-{ou_p} ({ou_w / max(ou_w + ou_l, 1):.1%})",
        "ou_edge_2_0": f"{ou20_w}-{ou20_l}-{ou20_p} ({ou20_w / max(ou20_w + ou20_l, 1):.1%})",
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-week", type=int, default=5)
    ap.add_argument("--end-week", type=int, default=15)
    ap.add_argument("--observed-weather", action="store_true", help="Sensitivity check using observed game-time weather")
    ap.add_argument("--no-injuries", action="store_true", help="Disable historical weekly injury reconstruction")
    args = ap.parse_args()
    r = run_backtest(
        args.start_week, args.end_week,
        use_historical_injuries=not args.no_injuries,
        use_observed_weather=args.observed_weather,
    )
    print(f"=== {r['season']} NFL WALK-FORWARD BACKTEST (Weeks {r['weeks']}, {r['weather_mode']}) ===")
    for k, v in r.items():
        print(f"  {k:<26}: {v}")
