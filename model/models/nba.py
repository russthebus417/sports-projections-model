"""NBA Projection Engine (V2.0 — player-aware injuries & consistent per-100-poss units).

Blueprint (research-brief.md + quant_spec.md + V2_DIRECTIVE.md):
  - Adjusted ORtg, DRtg (per 100 poss) & Pace from pbpstats 2026-27 team totals
  - Exponential recency decay (half-life 15 games) using recent ESPN game results,
    converted to per-100-possession units before blending with season Net Rating
  - Bayesian shrinkage (k=1500 possessions)
  - HFA (+2.2 pts, +0.8 DEN altitude, +0.5 UTA altitude)
  - Rest / B2B / 3-in-4 detection from recent ESPN schedule
  - Player-aware injury adjustments using pbpstats 2026-27 player totals (minutes,
    points, assists, rebounds, TS%, shrunk +/-) with persistent EntityId matching,
    distinguishing superstars from rotation/bench players and avoiding double-counting
    0-minute / long-term absences already baked into team season ratings
  - Discrete Normal with zero-margin redistribution & mean re-centering
"""
from __future__ import annotations

import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any

import pandas as pd

import config
from data import advanced, espn
from data.quality import DataProvenance
from data.types import Game
from models import nba_lineup, nba_context
from models.adjustments import injury_miss_prob
from models.player_factor_context import valid_split, nba_split_ratings, nba_rotation_split, nba_injury_split
from models.base import GameContext, Projection, ProjectionEngine
from models.distributions import (
    load_quant_defaults,
    nba_margin_pmf,
    settle_moneyline,
    shrinkage,
)


def _norm_player_name(name: str | None) -> str:
    if not name:
        return ""
    s = "".join(c for c in unicodedata.normalize("NFKD", str(name)) if not unicodedata.combining(c))
    s = s.lower().replace(".", "").replace("'", "").replace("-", " ")
    parts = [p for p in s.split() if p not in ("jr", "sr", "ii", "iii", "iv")]
    return " ".join(parts)


def estimate_nba_player_impact(row: dict[str, Any]) -> float:
    """Estimate single-game point impact above replacement from pbpstats player totals.

    Returns 0.0 for players with <50 season minutes (end-of-bench or absent all season,
    already baked into team season ratings). Bounded to [0.0, 6.5] points/game.
    """
    gp = float(row.get("GamesPlayed") or 0)
    mins = float(row.get("Minutes") or 0)
    if gp <= 0 or mins < 50.0:
        return 0.0

    mpg = mins / gp
    # Shrink minutes share slightly for small-sample players
    eff_mpg = shrinkage(mpg, gp, 12.0, 4.0)
    min_share = min(1.0, eff_mpg / 36.0)

    pts = float(row.get("Points") or 0)
    ast = float(row.get("Assists") or 0)
    reb = float(row.get("Rebounds") or 0)
    ts = float(row.get("TsPct") or 0.57)

    pts36 = 36.0 * pts / mins
    ast36 = 36.0 * ast / mins
    reb36 = 36.0 * reb / mins
    ts_bonus = max(-2.5, min(3.0, (ts - 0.57) * 18.0))

    # Box-score production composite (avg starter ~3.7, replacement ~1.7)
    prod = 0.14 * pts36 + 0.22 * ast36 + 0.10 * reb36 + ts_bonus
    box_vor = max(0.0, (prod - 1.70) * min_share * 0.85)

    # Starter/defensive role floor so low-usage defensive starters (e.g. Draymond) aren't zeroed
    role_floor = 0.95 * min_share if eff_mpg >= 20.0 else (0.35 * min_share if eff_mpg >= 12.0 else 0.0)

    # Shrunk on-court plus-minus per 100 possessions (k=1200 poss)
    pm_raw = row.get("PlusMinus")
    off_poss = float(row.get("OffPoss") or 0)
    pm_adj = 0.0
    if pm_raw is not None and off_poss >= 100.0:
        try:
            pm_per100 = 100.0 * float(pm_raw) / off_poss
            shrunk_pm = shrinkage(pm_per100, off_poss, 0.0, 1200.0)
            pm_adj = max(-0.8, min(1.5, shrunk_pm * 0.14 * min_share))
        except (TypeError, ValueError):
            pm_adj = 0.0

    impact = max(role_floor, box_vor) + pm_adj
    return round(max(0.0, min(6.5, impact)), 2)


class NBAEngine(ProjectionEngine):
    name = "nba_netrtg_v2_altitude"

    def __init__(self, season: str | None = None, adjustments=None):
        super().__init__("nba", adjustments)
        self.season = str(season) if season is not None else str(config.resolve_season("nba"))
        self._ratings: dict[str, Any] | None = None
        self._recent_games: dict[str, list[dict]] | None = None
        self._player_index: dict[str, Any] | None = None
        self._sdv_impact_loaded: bool = False
        self._lineup_data: dict[str, Any] | None = None

    def _load_lineup_data(self, before: str) -> dict[str, Any]:
        """Game logs and player ratings for the lineup model. Raises if anything needed is missing or old."""
        if self._lineup_data is None:
            sy = int(self.season.split("-")[0]) + 1 if "-" in self.season else int(self.season)
            teams, players = advanced.nba_season_logs(sy)
            imp_raw = advanced.nba_current_impact(sy)
            imp = imp_raw[imp_raw["as_of"].astype(str) <= before].sort_values("as_of").groupby("player_id").last()
            hist, names = nba_lineup.build_history(teams, players, before)
            self._lineup_data = {"hist": hist, "names": names, "rating": {int(p): float(v) for p, v in imp["current_impact"].items()},
                                 "latest": max(players["game_date"].astype(str).str[:10]), "before": before}
            try:
                from models.nba_pace import games_from_logs
                pace_games = games_from_logs(teams, sy)
                for side in ("home", "away"):
                    pace_games[side] = pace_games[side].map(config.norm_nba)
                self._lineup_data["pace_games"] = pace_games[pace_games.date < before]
            except Exception:
                pass
            try:
                self._lineup_data["split_rating"] = nba_split_ratings(imp_raw, before)
            except Exception:
                self._lineup_data["split_rating"] = {}
        return self._lineup_data

    def _lineup_view(self, abbr: str, inj_list: list[dict], before: str) -> tuple[dict, list[dict], list[str]]:
        d = self._load_lineup_data(before)
        team = config.norm_nba(abbr)
        h = d["hist"].get(team)
        if h is None or len(h.net) < nba_lineup.MIN_GAMES or not d["rating"]:
            raise ValueError(f"not enough games for {team}")
        # Logs normally run a day behind. More than four missed games means the feed has stopped.
        missed = sum(1 for g in (self._recent_games or {}).get(team, []) if g["done"] and d["latest"] < g["date"].isoformat() < before)
        if missed > 4:
            raise ValueError(f"game logs are {missed} games behind for {team}")
        listed = []
        for i in inj_list:
            pid = d["names"].get(team, {}).get(nba_lineup.norm_name(i.get("player")))
            if pid is not None:
                listed.append((pid, i, injury_miss_prob(i.get("status"))))
        v = nba_lineup.team_view(h, d["rating"], {pid: mp for pid, _, mp in listed})
        details, notes = [], []
        for pid, i, mp in sorted(listed, key=lambda x: -v["effect"].get(x[0], 0.0) * x[2]):
            pts = max(0.0, v["effect"].get(pid, 0.0))
            details.append({"player": i.get("player"), "player_id": f"nba:{pid}", "status": i.get("status") or "", "miss_prob": round(mp, 2),
                            "base_impact": round(pts, 2), "baked_mult": 1.0, "applied_pts": round(pts * mp, 2), "source": "lineup_model"})
            if pts * mp >= 0.45:
                notes.append(f"OUT: {abbr} {i.get('player')} (-{pts * mp:.1f}pts)" if mp >= 0.75 else f"Q: {abbr} {i.get('player')} ({i.get('status')}, -{pts * mp:.1f}pts)")
        # A missing match is not proof the player has never played or has no impact.
        known = {id(i) for _, i, _ in listed}
        details += [{"player": i.get("player"), "player_id": i.get("player_id"), "status": i.get("status") or "", "miss_prob": round(injury_miss_prob(i.get("status")), 2),
                     "base_impact": 0.0, "baked_mult": 1.0, "applied_pts": 0.0, "source": "unmatched_lineup_history"} for i in inj_list if id(i) not in known]
        return v, details, notes[:5]

    def _load_player_index(self) -> dict[str, Any]:
        """Load pbpstats player totals and index by (team, norm_name) and norm_name."""
        if self._player_index is not None:
            return self._player_index
        by_team_name: dict[tuple[str, str], dict[str, Any]] = {}
        by_name: dict[str, dict[str, Any]] = {}
        loaded = False
        # Load walk-forward-safe sportsdataverse nba_current_impact (latest as_of <= today)
        sdv_by_pid: dict[str, dict[str, float]] = {}
        try:
            # Map season "2026-27" -> 2027
            sy = int(self.season.split("-")[0]) + 1 if "-" in self.season else int(self.season)
            imp_df = advanced.nba_current_impact(sy)
            if imp_df is not None and not imp_df.empty and "player_id" in imp_df.columns:
                imp_df = imp_df.sort_values("as_of").groupby("player_id", as_index=False).last()
                for _, ir in imp_df.iterrows():
                    pid_s = str(int(ir["player_id"])) if pd.notna(ir["player_id"]) else ""
                    if pid_s:
                        sdv_by_pid[pid_s] = {
                            "o_imp": float(ir.get("o_current_impact") or 0.0),
                            "d_imp": float(ir.get("d_current_impact") or 0.0),
                            "imp": float(ir.get("current_impact") or 0.0),
                            "as_of": str(ir.get("as_of") or "")[:10],
                            "split_available": all(pd.notna(ir.get(k)) for k in ("o_current_impact", "d_current_impact", "current_impact")),
                        }
                self._sdv_impact_loaded = bool(sdv_by_pid)
        except Exception as e:  # keep running on backup ratings, but never silently
            print(f"WARNING: NBA player impact feed failed, using backup ratings: {e!r}")
            self._sdv_impact_loaded = False

        try:
            df = advanced.nba_player_totals(self.season)
            if not df.empty:
                loaded = True
                for _, r in df.iterrows():
                    rd = r.to_dict()
                    nm = _norm_player_name(rd.get("Name"))
                    if not nm:
                        continue
                    tm = config.norm_nba(str(rd.get("TeamAbbreviation") or ""))
                    gp = float(rd.get("GamesPlayed") or 0)
                    mins = float(rd.get("Minutes") or 0)
                    mpg = mins / max(gp, 1.0)
                    eid = str(int(rd["EntityId"])) if rd.get("EntityId") is not None else ""
                    if eid and eid in sdv_by_pid and gp > 0 and mins > 0:
                        # Minutes-redistribution replacement model (bench replacement = -2.5 pts/100)
                        si = sdv_by_pid[eid]
                        vor_100 = max(0.0, si["imp"] - (-2.5))
                        impact = round(max(0.0, min(7.5, vor_100 * (mpg / 48.0))), 2)
                        o_vor = max(0.0, si["o_imp"] - (-1.25))
                        d_vor = max(0.0, si["d_imp"] - (-1.25))
                        tot_vor = o_vor + d_vor
                        off_share = (o_vor / tot_vor) if tot_vor > 0.05 else 0.65
                        split_verified = si["split_available"] and valid_split(si["o_imp"], si["d_imp"], si["imp"])
                        imp_src = "sdv_current_impact"
                    else:
                        impact = estimate_nba_player_impact(rd)
                        off_share = 0.70
                        split_verified = False
                        imp_src = "pbpstats"
                    entry = {
                        "player_id": f"nba:{eid}" if eid else None,
                        "name": rd.get("Name"),
                        "team": tm,
                        "games": gp,
                        "minutes": mins,
                        "mpg": round(mpg, 1),
                        "impact_pts": impact,
                        "off_share": round(off_share, 3),
                        "split_verified": split_verified,
                        "split_as_of": si["as_of"] if split_verified else None,
                        "source": imp_src,
                    }
                    by_team_name[(tm, nm)] = entry
                    prev = by_name.get(nm)
                    if prev is None or entry["minutes"] > prev["minutes"]:
                        by_name[nm] = entry
        except Exception:
            loaded = False
        self._player_index = {
            "loaded": loaded, "sdv_loaded": self._sdv_impact_loaded,
            "by_team_name": by_team_name, "by_name": by_name,
        }
        return self._player_index

    def _load_recent_schedule(self, ref_date: datetime) -> dict[str, list[dict]]:
        """Pull last 14 days of NBA scoreboards from ESPN (cached) for recency & B2B/3-in-4."""
        if self._recent_games is not None:
            return self._recent_games
        by_team: dict[str, list[dict]] = {}
        ref_d = ref_date.astimezone(ZoneInfo(config.LOCAL_TZ)).date()
        for days_ago in range(1, 15):
            d_str = (ref_d - timedelta(days=days_ago)).strftime("%Y%m%d")
            try:
                gs = espn.scoreboard("nba", d_str)
            except Exception:
                continue
            for g in gs:
                gd = (ref_d - timedelta(days=days_ago))
                done = g.home.score is not None and g.away.score is not None and "FINAL" in (g.status or "").upper()
                h_ab = config.norm_nba(g.home.abbr)
                a_ab = config.norm_nba(g.away.abbr)
                by_team.setdefault(h_ab, []).append({
                    "date": gd, "opp": a_ab, "home": True, "done": done,
                    "start_utc": g.start_utc.isoformat() if g.start_utc else None, "venue_team": h_ab, "neutral": g.neutral_site,
                    "margin": (g.home.score - g.away.score) if done else None,
                    "total": (g.home.score + g.away.score) if done else None,
                })
                by_team.setdefault(a_ab, []).append({
                    "date": gd, "opp": h_ab, "home": False, "done": done,
                    "start_utc": g.start_utc.isoformat() if g.start_utc else None, "venue_team": h_ab, "neutral": g.neutral_site,
                    "margin": (g.away.score - g.home.score) if done else None,
                    "total": (g.home.score + g.away.score) if done else None,
                })
        self._recent_games = by_team
        return by_team

    def _load_ratings(self, ref_date: datetime) -> dict[str, Any]:
        if self._ratings is not None:
            return self._ratings
        qd = load_quant_defaults()
        k_poss = qd["weighting"]["shrinkage_k"]["NBA_rating"]["k"]
        hl = qd["weighting"]["recency_half_life_games"]["NBA"]

        df = advanced.nba_team_totals(self.season)
        if df.empty:
            self._ratings = {"teams": {}, "lg_ortg": 114.0, "lg_pace": 99.5}
            return self._ratings

        df = df.copy()
        df["ortg"] = 100.0 * df["Points"] / df["OffPoss"].clip(lower=1)
        df["drtg"] = 100.0 * df["OpponentPoints"] / df["DefPoss"].clip(lower=1)
        lg_ortg = float(100.0 * df["Points"].sum() / max(df["OffPoss"].sum(), 1))
        lg_pace = float(df["Pace"].mean())

        recent = self._load_recent_schedule(ref_date)

        teams: dict[str, dict[str, float]] = {}
        for _, r in df.iterrows():
            ab = str(r["TeamAbbreviation"]).upper()
            off_poss = float(r["OffPoss"])
            def_poss = float(r["DefPoss"])
            s_ortg = shrinkage(float(r["ortg"]), off_poss, lg_ortg, k_poss)
            s_drtg = shrinkage(float(r["drtg"]), def_poss, lg_ortg, k_poss)
            s_pace = shrinkage(float(r["Pace"]), float(r["GamesPlayed"]) * 100.0, lg_pace, 600.0)

            # Blend with exponentially decayed recent margin converted to per-100-possession units
            rec_done = [x for x in recent.get(ab, []) if x["done"] and x["margin"] is not None]
            rec_done.sort(key=lambda x: x["date"], reverse=True)
            rec_adj = 0.0
            if rec_done:
                ws = [0.5 ** (i / hl) for i in range(len(rec_done))]
                # Subtract ~2.2 home court from home games when measuring recent strength
                hfa_ref = config.SPORTS["nba"].home_adv_pts
                ms = [x["margin"] - (hfa_ref if x["home"] else -hfa_ref) for x in rec_done]
                rec_margin_per_game = sum(w * m for w, m in zip(ws, ms)) / sum(ws)
                # Convert raw points/game to per-100-possession units to match season_net
                rec_net_per100 = rec_margin_per_game * 100.0 / max(s_pace, 85.0)
                season_net = s_ortg - s_drtg
                # OOS-verified V2.3 75/25 full-season/recency blend for team net rating (ML Brier -0.0026, SP -0.0004, TOT 0.0000)
                rec_adj = 0.25 * (rec_net_per100 - season_net)

            teams[ab] = {
                "ortg": s_ortg + 0.5 * rec_adj,
                "drtg": s_drtg - 0.5 * rec_adj,
                "net": (s_ortg - s_drtg) + rec_adj,
                "pace": s_pace,
                "games": float(r["GamesPlayed"]),
            }

        box: dict[str, dict[str, float]] = {}
        for _, r in df.iterrows():
            v = lambda k: float(r[k]) if k in df.columns and pd.notna(r[k]) else float("nan")
            shots, gp = max(v("FG2A") + v("FG3A"), 1), max(v("GamesPlayed"), 1)
            box[str(r["TeamAbbreviation"]).upper()] = {"three": v("FG3M") / max(v("FG3A"), 1), "three_share": v("FG3A") / shots, "rim": v("AtRimFGM") / max(v("AtRimFGA"), 1), "rim_share": v("AtRimFGA") / shots, "second": v("SecondChancePoints") / gp, "tov": v("Turnovers") / gp}
        self._ratings = {"teams": teams, "lg_ortg": lg_ortg, "lg_pace": lg_pace, "box": box}
        return self._ratings

    def _matchup(self, home: str, away: str) -> dict | None:
        import matchup
        try:
            teams = (self._ratings or {}).get("teams") or {}; box = (self._ratings or {}).get("box") or {}; c = lambda k: matchup.column(teams, k); b = lambda k: matchup.column(box, k); pct, one = lambda v: f"{v:.1%}", lambda v: f"{v:.1f}"
            return matchup.build(home, away, [("Scoring", c("ortg"), c("drtg"))],
                                 [("Points per 100 possessions", c("ortg"), True, one), ("Allowed per 100 possessions", c("drtg"), False, one), ("Three-point shooting", b("three"), True, pct), ("Shots that are threes", b("three_share"), None, pct), ("Shooting at the rim", b("rim"), True, pct),
                                  ("Shots at the rim", b("rim_share"), None, pct), ("Second-chance points a game", b("second"), True, one), ("Turnovers a game", b("tov"), False, one), ("Pace (possessions a game)", c("pace"), None, one)], "Recent games count more in the first two.")
        except Exception as e:      # an extra, never a reason to lose the projection
            print(f"NBA matchup skipped: {type(e).__name__}"); return None

    def _referees(self, day, away: str, home: str) -> dict | None:
        """Tonight's crew and what it does to the total. Nothing until the crew is posted."""
        import nba_refs
        try:
            if getattr(self, "_crews_for", None) != day:
                self._crews_for, self._crews, self._ref_state = day, {}, None
                if day == datetime.now(ZoneInfo(config.LOCAL_TZ)).date():
                    self._crews = nba_refs.crews(day); self._ref_state = nba_refs.load(day) if self._crews else None
            crew = self._crews.get((away, home))
            return nba_refs.effect(self._ref_state, crew) if crew and self._ref_state else None
        except Exception as e:      # an extra, never a reason to lose the projection
            print(f"WARNING: referees not used: {e!r}"); self._crews = {}; return None

    def _rest_info(self, ab: str, game_date, is_home: bool, recent: dict[str, list[dict]]) -> tuple[float, dict]:
        dates = sorted({x["date"] for x in recent.get(ab, []) if x["date"] < game_date}, reverse=True)
        rest_days = (game_date - dates[0]).days - 1 if dates else 2
        b2b = rest_days == 0
        # 3-in-4: played >= 2 games in the prior 3 calendar days
        g_last_3 = sum(1 for d in dates if 1 <= (game_date - d).days <= 3)
        three_in_4 = g_last_3 >= 2
        rp = load_quant_defaults().get("weighting", {}).get("nba_rest_priors", {})
        h_b2b = float(rp.get("home_b2b", -1.8))
        a_b2b = float(rp.get("away_b2b", -1.5))
        t34 = float(rp.get("three_in_four", -0.7))
        cap_rest = int(rp.get("rest_diff_cap", 2))
        eff_rest = min(rest_days, cap_rest + 1)
        delta = 0.0
        if b2b:
            delta += h_b2b if is_home else a_b2b
        if three_in_4 and not b2b:
            delta += t34
        elif three_in_4 and b2b:
            delta += 0.5 * t34
        if eff_rest >= 3:
            delta += 0.35
        return round(delta, 2), {"rest_days": rest_days, "b2b": b2b, "three_in_4": three_in_4, "delta": round(delta, 2)}

    def _injury_delta(
        self,
        team_abbr: str,
        inj_list: list[dict],
        now_utc: datetime,
        ctx: GameContext,
    ) -> tuple[float, list[str], list[dict]]:
        cap = load_quant_defaults()["injuries"]["team_adjustment_cap"]["NBA"]
        pidx = self._load_player_index()
        team_norm = config.norm_nba(team_abbr)
        if not pidx["loaded"] and inj_list:
            ctx.data_quality.mark_fallback("nba_player_stats_unavailable", 0.85)
        elif not pidx.get("sdv_loaded") and inj_list:
            ctx.data_quality.mark_fallback("nba_current_impact_fallback_pbpstats", 0.94)

        pen = 0.0
        notes = []
        details = []
        for item in inj_list:
            mp = injury_miss_prob(item.get("status"))
            if mp <= 0:
                continue
            name = item.get("player") or "?"
            status = item.get("status") or ""
            # Discount long-term absences (>10 days old) already reflected in season Net Rating
            baked = 1.0
            dt_str = item.get("date")
            if dt_str:
                try:
                    idt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                    days_out = (now_utc - idt).days
                    if days_out >= 14:
                        baked = 0.25
                    elif days_out >= 7:
                        baked = 0.60
                except ValueError:
                    pass

            norm_nm = _norm_player_name(name)
            p_entry = None
            if pidx["loaded"]:
                p_entry = pidx["by_team_name"].get((team_norm, norm_nm)) or pidx["by_name"].get(norm_nm)
                if p_entry is not None:
                    base_impact = p_entry["impact_pts"]
                    source_tag = "pbpstats_player"
                    pid = p_entry["player_id"] or item.get("player_id")
                else:
                    # Player not in active season pbpstats table -> 0 season minutes (already baked in)
                    base_impact = 0.0
                    source_tag = "absent_all_season"
                    pid = item.get("player_id")
            else:
                base_impact = 1.20
                source_tag = "fallback_flat"
                pid = item.get("player_id")

            val = base_impact * mp * baked
            pen += val
            details.append({
                "player": name,
                "player_id": pid,
                "status": status,
                "miss_prob": round(mp, 2),
                "base_impact": round(base_impact, 2),
                "baked_mult": round(baked, 2),
                "applied_pts": round(val, 2),
                "source": source_tag,
                "off_share": p_entry.get("off_share") if p_entry and p_entry.get("team")==team_norm and p_entry.get("split_verified") and (now_utc.astimezone(ZoneInfo(config.LOCAL_TZ)).date()-timedelta(days=21)).isoformat() <= str(p_entry.get("split_as_of") or "") < now_utc.astimezone(ZoneInfo(config.LOCAL_TZ)).date().isoformat() else None,
            })
            if val >= 0.45:
                if 0.4 <= mp < 0.7:
                    notes.append(f"Q: {team_abbr} {name} ({status}, -{val:.1f}pts)")
                elif mp >= 0.75:
                    notes.append(f"OUT: {team_abbr} {name} (-{val:.1f}pts)")
        return round(min(pen, cap), 2), notes[:5], details

    def project_raw(self, game: Game, ctx: GameContext) -> Projection:
        ref_dt = game.start_utc or datetime.now(timezone.utc)
        ratings = self._load_ratings(ref_dt)
        recent = self._load_recent_schedule(ref_dt)

        h_ab = config.norm_nba(game.home.abbr)
        a_ab = config.norm_nba(game.away.abbr)
        hr = ratings["teams"].get(h_ab)
        ar = ratings["teams"].get(a_ab)
        if not hr or not ar:
            ctx.data_quality.mark_missing("nba_team_ratings", 0.5)
            return Projection(
                game.sport, game.event_id, self.name,
                notes=["missing pbpstats NBA ratings"],
                data_quality=ctx.data_quality.to_dict(),
            )

        ctx.data_quality.record_provenance(DataProvenance(
            source="pbpstats_team_and_player",
            effective_date=ref_dt.date().isoformat(),
            game_id=game.event_id,
            confirmation_status="confirmed",
        ))

        lg_ortg = ratings["lg_ortg"]
        lg_pace = ratings["lg_pace"]

        # Expected pace (65% teams average, 35% league mean)
        game_pace = 0.65 * (0.5 * (hr["pace"] + ar["pace"])) + 0.35 * lg_pace
        h_ortg_exp = lg_ortg + (hr["ortg"] - lg_ortg) + (ar["drtg"] - lg_ortg)
        a_ortg_exp = lg_ortg + (ar["ortg"] - lg_ortg) + (hr["drtg"] - lg_ortg)

        h_pts = h_ortg_exp * game_pace / 100.0
        a_pts = a_ortg_exp * game_pace / 100.0

        # HFA + altitude
        hfa = 0.0 if game.neutral_site else config.SPORTS["nba"].home_adv_pts
        altitude = nba_lineup.altitude_bonus(h_ab, game.neutral_site)
        hfa += altitude
        h_pts += 0.5 * hfa
        a_pts -= 0.5 * hfa

        # Rest / B2B / 3-in-4
        gdate = ref_dt.astimezone(ZoneInfo(config.LOCAL_TZ)).date()
        h_rest_d, h_rest = self._rest_info(h_ab, gdate, True, recent)
        a_rest_d, a_rest = self._rest_info(a_ab, gdate, False, recent)
        h_pts += h_rest_d
        a_pts += a_rest_d

        # Player-aware injuries
        h_inj, h_notes, h_det = self._injury_delta(game.home.abbr, ctx.injuries.get(game.home.abbr, []), ref_dt, ctx)
        a_inj, a_notes, a_det = self._injury_delta(game.away.abbr, ctx.injuries.get(game.away.abbr, []), ref_dt, ctx)
        research_old_injury_total = -0.4 * (h_inj + a_inj)
        rotation_research = None
        player_split_research = None
        injury_split_research = None
        try:
            hi, ai = nba_injury_split(h_det, h_inj), nba_injury_split(a_det, a_inj)
            if hi or ai:
                from forecast_pilot import injury_coverage
                injury_split_research = {"home": hi, "away": ai, "total_delta": (hi or {}).get("delta", 0.) + (ai or {}).get("delta", 0.),
                                         "live_eligible": injury_coverage(h_det) and injury_coverage(a_det)}
        except Exception:
            pass
        # Missing a star hurts team margin by full impact; ~70% on offense, ~30% on defense (opponent scores more)
        h_pts -= 0.70 * h_inj
        a_pts += 0.30 * h_inj
        a_pts -= 0.70 * a_inj
        h_pts += 0.30 * a_inj

        crew = self._referees(gdate, a_ab, h_ab)
        if crew:
            h_pts += 0.5 * crew["delta_total"]; a_pts += 0.5 * crew["delta_total"]

        proj_margin = h_pts - a_pts
        proj_total = max(185.0, min(265.0, h_pts + a_pts))

        # Who is playing tonight, against who usually plays. Replaces the fixed injury subtraction in the margin.
        method = "team rating and injury subtraction"
        how_lineup = None
        try:
            hv, h_det, h_notes = self._lineup_view(game.home.abbr, ctx.injuries.get(game.home.abbr, []), gdate.isoformat())
            av, a_det, a_notes = self._lineup_view(game.away.abbr, ctx.injuries.get(game.away.abbr, []), gdate.isoformat())
            proj_margin = nba_lineup.margin(hv, av, h_rest, a_rest, game.neutral_site, home_abbr=h_ab)
            h_pts, a_pts = (proj_total + proj_margin) / 2.0, (proj_total - proj_margin) / 2.0
            method = "lineup"
            try:
                import how
                ld = self._lineup_data
                if "well" not in ld: ld["well"] = {t: nba_lineup.team_view(x, ld["rating"], {}) for t, x in ld["hist"].items() if len(x.net) >= nba_lineup.MIN_GAMES}
                views = ld["well"]; talent = {t: nba_lineup.roster(v, v["lineup"]) for t, v in views.items()}; middle = sum(talent.values()) / len(talent)
                notes_ = {}
                for s, t, det, r in (("home", h_ab, h_det, h_rest), ("away", a_ab, a_det, a_rest)):
                    n = lambda k: {x: v[k] for x, v in views.items()}; rate = lambda k: {x: v[k] for x, v in ratings["teams"].items() if v.get(k) is not None}; me = ratings["teams"][t]
                    notes_.update({f"season_{s}": how.said(f"{views[t]['season']:+.1f} points per 100 possessions this season", how.place(n("season"), t)), f"recent_{s}": how.said(f"{views[t]['recent']:+.1f} per 100 lately", how.place(n("recent"), t)),
                                   f"talent_{s}": how.said("healthy rotation ranks " + how.place(talent, t)), f"missing_{s}": how.said(*how.names(det, most=5)), f"tired_{s}": how.said("back-to-back" if r["b2b"] else "third game in four nights" if r["three_in_4"] else ""),
                                   f"attack_{s}": how.said(f"scores {me['ortg']:.1f} per 100 possessions", how.place(rate("ortg"), t)), f"defense_{s}": how.said(f"allows {me['drtg']:.1f} per 100 possessions", how.place(rate("drtg"), t, False)), f"pace_{s}": how.said(f"{me['pace']:.1f} possessions a game", how.place(rate("pace"), t) and "pace " + how.place(rate("pace"), t))})
                if crew: notes_["refs"] = how.said(", ".join(crew["crew"]), f"whose games see {abs(crew['extra_free_throws']):.1f} {'more' if crew['extra_free_throws'] >= 0 else 'fewer'} free throws than usual")
                how_lineup = {"pieces": nba_lineup.pieces(hv, av, h_rest, a_rest, game.neutral_site, h_ab, (views[h_ab]["lineup"], views[a_ab]["lineup"]), middle), "notes": notes_,
                              "total": {"start": 2 * lg_ortg * lg_pace / 100, "pieces": [(k + s, v) for s, x, pen, r in (("_home", hr, h_inj, h_rest_d), ("_away", ar, a_inj, a_rest_d)) for k, v in
                                        (("attack", (x["ortg"] - lg_ortg) * game_pace / 100), ("defense", (x["drtg"] - lg_ortg) * game_pace / 100), ("pace", 2 * lg_ortg * .65 * .5 * (x["pace"] - lg_pace) / 100), ("missing", -.4 * pen), ("tired", r))] + ([("refs", crew["delta_total"])] if crew else [])}}
            except Exception as e:
                print(f"NBA breakdown skipped: {type(e).__name__}")
        except Exception as e:  # the older method still gives a usable number, but say so
            print(f"WARNING: lineup model unavailable for {game.label}: {e!r}")
            ctx.data_quality.mark_fallback("nba_lineup_unavailable", 0.90)

        # Shadow research must not affect production even if inputs are unavailable.
        try:
            if method == "lineup" and self._lineup_data.get("before") == gdate.isoformat():
                rh = nba_context.rotation_context(self._lineup_data["hist"][h_ab], hv["minutes"])
                ra = nba_context.rotation_context(self._lineup_data["hist"][a_ab], av["minutes"])
                if rh and ra:
                    rotation_research = {"home": rh, "away": ra}
        except Exception as e:
            print(f"NBA rotation research skipped: {type(e).__name__}")
        try:
            if method == "lineup" and self._lineup_data.get("before") == gdate.isoformat():
                split = self._lineup_data.get("split_rating") or {}
                hs = nba_rotation_split(self._lineup_data["hist"][h_ab], hv["minutes"], split)
                aas = nba_rotation_split(self._lineup_data["hist"][a_ab], av["minutes"], split)
                if hs and aas:
                    player_split_research = {"home": hs, "away": aas}
        except Exception:
            pass
        adjusted_pace_research = None
        try:
            from models.nba_pace import snapshot
            if self._lineup_data and self._lineup_data.get("before") == gdate.isoformat() and "pace_games" in self._lineup_data:
                adjusted_pace_research = snapshot(self._lineup_data["pace_games"], gdate.isoformat(), h_ab, a_ab)
        except Exception:
            pass
        travel_research = None
        try:
            th = nba_context.travel_context(recent.get(h_ab, []), h_ab, ref_dt, game.neutral_site)
            ta = nba_context.travel_context(recent.get(a_ab, []), h_ab, ref_dt, game.neutral_site)
            if th and ta:
                travel_research = {"home": th, "away": ta}
        except Exception as e:
            print(f"NBA travel research skipped: {type(e).__name__}")

        m_pmf = nba_margin_pmf(proj_margin)
        w, _, _ = settle_moneyline(m_pmf, "nba")

        notes = h_notes + a_notes
        if h_rest["b2b"]:
            notes.append(f"{game.home.abbr} home B2B")
        if a_rest["b2b"]:
            notes.append(f"{game.away.abbr} road B2B")

        base_conf = min(1.0, min(hr["games"], ar["games"]) / 20.0)
        conf = round(base_conf * ctx.data_quality.confidence_multiplier, 3)

        return Projection(
            sport=game.sport,
            event_id=game.event_id,
            model_name=self.name,
            proj_margin_home=round(proj_margin, 2),
            proj_total=round(proj_total, 2),
            home_win_prob=round(w, 4),
            proj_home_score=round(h_pts, 2),
            proj_away_score=round(a_pts, 2),
            confidence=conf,
            adjustments={
                "method": method,
                "referees": crew, "shared_total": {"key": "refs", "delta": crew["delta_total"]} if crew else None,
                "how": how_lineup,
                "matchup": self._matchup(h_ab, a_ab),
                "nba_research": {"rotation": rotation_research, "travel": travel_research, "baseline_pace": game_pace,
                                 "adjusted_pace": adjusted_pace_research,
                                 "player_split": player_split_research, "injury_split": injury_split_research,
                                 "baseline_injury_total": research_old_injury_total, "points_per_possession": (h_ortg_exp + a_ortg_exp)/100},
                "home_injury_details": h_det, "away_injury_details": a_det,   # both methods price these players
                "net_rtg": {
                    game.home.abbr: round(hr["net"], 2),
                    game.away.abbr: round(ar["net"], 2),
                    "proj_pace": round(game_pace, 1),
                },
                "hfa": hfa,
                "altitude_bonus": altitude,
                "rest": {game.home.abbr: h_rest, game.away.abbr: a_rest},
                "injuries": {
                    game.home.abbr: {"penalty_pts": h_inj, "flags": h_notes, "players": h_det},
                    game.away.abbr: {"penalty_pts": a_inj, "flags": a_notes, "players": a_det},
                },
            },
            notes=notes,
            data_quality=ctx.data_quality.to_dict(),
        )
