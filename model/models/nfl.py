"""NFL Projection Engine.

Blueprint (research-brief.md + quant_spec.md):
  - Schedule-adjusted Pass (67%) & Rush (33%) EPA/play + Success Rate from nflverse PBP
  - Garbage-time capped (WP 5%-95%) and fumble-lost plays downweighted 50%
  - Exponential recency decay (half-life 6 games) + Bayesian shrinkage (k=250 EPA, k=200 SR)
  - HFA (+1.6, +0.5 DEN altitude, 0 neutral) + rest/bye/short-week from nflverse schedule
  - QB & key-starter injury adjustments (net of recent absences, unit stacking, capped at 10 pts)
  - Open-Meteo outdoor weather adjustment (wind/temp/rain/snow; 0 for domes)
  - From 2026: margins come from models/nfl_rating.py (last season + starting quarterback); totals stay play-by-play based
  - Discrete key-number hybrid distribution (models/distributions.py)
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

import config
from data import advanced
from data.types import Game
from models.adjustments import injury_miss_prob, nfl_weather_delta
from models.base import GameContext, Projection, ProjectionEngine
from models import nfl_rating
from models.distributions import (
    conditional_win_prob,
    load_quant_defaults,
    nfl_margin_pmf,
    settle_moneyline,
    shrinkage,
)

# Position value above replacement (points) for starters
POS_VALUE = {
    "QB": 4.5,
    "WR": 0.65, "OT": 0.65, "T": 0.65, "DE": 0.60, "EDGE": 0.65, "OLB": 0.50, "CB": 0.65,
    "TE": 0.40, "RB": 0.40, "G": 0.40, "OG": 0.40, "C": 0.45, "DT": 0.45, "NT": 0.35,
    "LB": 0.40, "ILB": 0.40, "MLB": 0.40, "S": 0.45, "FS": 0.45, "SS": 0.45, "DB": 0.45,
    "K": 0.25, "P": 0.10,
}
OL_POS = {"OT", "T", "G", "OG", "C", "OL"}
DB_POS = {"CB", "S", "FS", "SS", "DB"}
OFF_POS = {"QB", "WR", "TE", "RB", "OT", "T", "G", "OG", "C", "OL"}
DEF_POS = {"DE", "EDGE", "OLB", "CB", "DT", "NT", "LB", "ILB", "MLB", "S", "FS", "SS", "DB"}


# Research/qb_status.py: starters listed questionable who practiced fully sat 3 times in 35 (2016-26). The rest sat about half the time.
QB_FULL_PRACTICE = 0.10


def how_names(name) -> list[str]:
    """A name to show, or nothing: never a player ID."""
    return [name] if isinstance(name, str) and name.strip() else []


def posted_starters(path: str | None = None, now: datetime | None = None) -> dict[tuple[str, str], str]:
    """Fresh, game-specific quarterback listing leads. Prices never enter the rating."""
    if config.standalone_predictions():
        return {}
    path = path or os.environ.get("POSTED_PROPS")
    try:
        board = json.loads(Path(path).read_text()); now = now or datetime.now(timezone.utc)
        captured = datetime.fromisoformat(board["generated_at"])
        if not 0 <= (now - captured).total_seconds() <= 12 * 3600:
            return {}
        found: dict[tuple[str, str], dict[str, set[str]]] = {}
        for key, players in board["games"].items():
            if not key.startswith("nfl:"):
                continue
            # New boards preserve the exact event kickoff. Older boards can still
            # supply a game-specific lead, but never a lead from another fixture.
            info = (board.get("game_info") or {}).get(key) or {}
            if info:
                start = datetime.fromisoformat(info["start_utc"])
                if not captured <= now < start:
                    continue
            for name, r in players.items():
                team = r.get("team")
                if not team or not isinstance(name, str) or not name.strip():
                    continue
                books = {str(b["book"]).strip().lower() for b in ((r.get("stats") or {}).get("pass_yds") or {}).get("books") or [] if b.get("book")}
                if books:
                    found.setdefault((key, config.norm_nfl(str(team))), {})[name] = books
        # Even a second QB with one or two valid listings is a conflicting lead.
        return {k: next(iter(v)) for k, v in found.items() if len(v) == 1 and len(next(iter(v.values()))) >= 3}
    except (TypeError, OSError, ValueError, KeyError, AttributeError):
        return {}


def qb_name_key(name: str) -> str:
    """Match nflverse's abbreviated passer name to a full name, not surname alone."""
    name = str(name).lower().strip()
    name = re.sub(r"[ ,]+(?:jr|sr|ii|iii|iv)\.?$", "", name)
    # Initial-dot names (P.Mahomes) and full names (Patrick Mahomes).
    match = re.match(r"^([a-z])[a-z.'-]*[ .]+(.+)$", name)
    if not match:
        return ""
    return match[1] + ":" + re.sub(r"[^a-z0-9]", "", match[2])


def quarterback_names(rows) -> dict[tuple[str, str], str]:
    """Only unambiguous team/name keys can identify a quarterback."""
    found = {}
    for tm, pid, name in rows:
        if not isinstance(tm, str) or not isinstance(pid, str):
            continue
        k = qb_name_key(name)
        if k:
            found.setdefault((config.norm_nfl(tm), k), set()).add(pid)
    return {k: next(iter(v)) for k, v in found.items() if len(v) == 1}


class NFLEngine(ProjectionEngine):
    name = "nfl_epa_v2"

    def __init__(self, season: int | None = None, max_week: int | None = None,
                 pbp_df: pd.DataFrame | None = None, games_df: pd.DataFrame | None = None,
                 adjustments=None):
        super().__init__("nfl", adjustments)
        self.season = int(season) if season is not None else int(config.resolve_season("nfl"))
        self.max_week = max_week
        self._pbp = pbp_df
        self._games = games_df
        self._player_wk: pd.DataFrame | None = None
        self._snaps: pd.DataFrame | None = None
        self._player_val_cache: dict[int | None, dict[str, Any]] = {}
        self._ratings_cache: dict[int | None, dict[str, Any]] = {}
        self._margin: Any = None
        self._pressure_cache: dict[int, dict] = {}

    def _get_pbp(self) -> pd.DataFrame:
        if self._pbp is None:
            self._pbp = advanced.nflverse_pbp(self.season)
        return self._pbp

    def _get_games(self) -> pd.DataFrame:
        if self._games is None:
            g = advanced.nflverse_games()
            self._games = g[g["season"] == self.season].copy()
        return self._games

    def build_ratings(self, max_week: int | None = None) -> dict[str, Any]:
        """Compute schedule-adjusted, recency-weighted NFL team ratings using only weeks <= max_week."""
        mw = self.max_week if max_week is None else max_week
        if mw in self._ratings_cache:
            return self._ratings_cache[mw]

        qd = load_quant_defaults()
        hl = qd["weighting"]["recency_half_life_games"]["NFL"]
        k_epa = qd["weighting"]["shrinkage_k"]["NFL_epa_per_play"]["k"]
        k_sr = qd["weighting"]["shrinkage_k"]["NFL_success_rate"]["k"]

        pbp = self._get_pbp()
        if mw is not None:
            pbp = pbp[pbp["week"] <= mw]

        # Filter to real pass/rush plays, non-null EPA, garbage-time capped
        mask = pbp["epa"].notna() & pbp["posteam"].notna() & pbp["defteam"].notna()
        is_pass = pbp["pass"].fillna(0) == 1 if "pass" in pbp.columns else (pbp["pass_attempt"].fillna(0) == 1)
        is_rush = pbp["rush"].fillna(0) == 1 if "rush" in pbp.columns else (pbp["rush_attempt"].fillna(0) == 1)
        mask &= (is_pass | is_rush)
        if "wp" in pbp.columns:
            wp_ok = pbp["wp"].isna() | ((pbp["wp"] >= 0.05) & (pbp["wp"] <= 0.95))
            mask &= wp_ok

        p = pbp.loc[mask, [c for c in ["game_id", "week", "posteam", "defteam", "epa", "success",
                                        "pass", "rush", "fumble_lost", "passer_player_name"] if c in pbp.columns]].copy()

        # Downweight fumble luck by 50%
        if "fumble_lost" in p.columns:
            fl = p["fumble_lost"].fillna(0) == 1
            p.loc[fl, "epa"] = p.loc[fl, "epa"] * 0.5

        if "success" not in p.columns:
            p["success"] = (p["epa"] > 0).astype(float)
        p["is_pass"] = (p["pass"].fillna(0) == 1).astype(int) if "pass" in p.columns else 0
        p["is_rush"] = (p["rush"].fillna(0) == 1).astype(int) if "rush" in p.columns else 0

        # Track recent starting QBs (last 3 weeks per team) so we know who is baked into ratings
        recent_qbs: dict[str, set[str]] = {}
        if "passer_player_name" in p.columns and len(p):
            max_w_seen = int(p["week"].max())
            rec_p = p[(p["week"] >= max_w_seen - 2) & p["passer_player_name"].notna()]
            for team, grp in rec_p.groupby("posteam"):
                counts = grp["passer_player_name"].value_counts()
                # QBs with >= 10 dropbacks in last 3 weeks
                recent_qbs[str(team)] = {str(nm).lower() for nm, cnt in counts.items() if cnt >= 10}

        # Per-game team-offense rows
        rows = []
        for (gid, wk, off_t, def_t), g in p.groupby(["game_id", "week", "posteam", "defteam"]):
            gp = g[g["is_pass"] == 1]
            gr = g[g["is_rush"] == 1]
            rows.append({
                "game_id": gid, "week": int(wk), "off": str(off_t), "def": str(def_t),
                "pass_epa": float(gp["epa"].mean()) if len(gp) else 0.0,
                "pass_n": int(len(gp)),
                "rush_epa": float(gr["epa"].mean()) if len(gr) else 0.0,
                "rush_n": int(len(gr)),
                "sr": float(g["success"].mean()) if len(g) else 0.45,
                "n": int(len(g)),
            })
        gdf = pd.DataFrame(rows)
        if gdf.empty:
            res = {"teams": {}, "lg_pts": 22.3, "lg_plays": 62.0, "lg_sr": 0.45, "recent_qbs": {}}
            self._ratings_cache[mw] = res
            return res

        # Assign recency weights per team (half-life = 6 games)
        gdf = gdf.sort_values(["week", "game_id"]).reset_index(drop=True)
        teams = sorted(set(gdf["off"]).union(set(gdf["def"])))
        off_age = {}
        def_age = {}
        for t in teams:
            og = gdf[gdf["off"] == t].index.tolist()
            for rank, idx in enumerate(reversed(og)):
                off_age[idx] = 0.5 ** (rank / hl)
            dg = gdf[gdf["def"] == t].index.tolist()
            for rank, idx in enumerate(reversed(dg)):
                def_age[idx] = 0.5 ** (rank / hl)
        gdf["w_off"] = [off_age[i] for i in gdf.index]
        gdf["w_def"] = [def_age[i] for i in gdf.index]

        lg_pass = float((gdf["pass_epa"] * gdf["pass_n"]).sum() / max(gdf["pass_n"].sum(), 1))
        lg_rush = float((gdf["rush_epa"] * gdf["rush_n"]).sum() / max(gdf["rush_n"].sum(), 1))
        lg_sr = float((gdf["sr"] * gdf["n"]).sum() / max(gdf["n"].sum(), 1))
        lg_plays = float(gdf["n"].mean())

        # League average points/team from completed games <= max_week
        games = self._get_games()
        done = games[games["home_score"].notna()]
        if mw is not None:
            done = done[done["week"] <= mw]
        lg_pts = float(0.5 * (done["home_score"].mean() + done["away_score"].mean())) if len(done) else 22.3

        # Iterative schedule adjustment (6 iterations)
        off_pass = {t: lg_pass for t in teams}
        def_pass = {t: lg_pass for t in teams}
        off_rush = {t: lg_rush for t in teams}
        def_rush = {t: lg_rush for t in teams}
        off_sr = {t: lg_sr for t in teams}
        def_sr = {t: lg_sr for t in teams}

        for _ in range(6):
            new_op, new_dp, new_or, new_dr, new_osr, new_dsr = {}, {}, {}, {}, {}, {}
            for t in teams:
                og = gdf[gdf["off"] == t]
                if len(og):
                    wp = og["w_off"] * og["pass_n"]
                    wr = og["w_off"] * og["rush_n"]
                    wn = og["w_off"] * og["n"]
                    adj_p = og["pass_epa"] - og["def"].map(def_pass) + lg_pass
                    adj_r = og["rush_epa"] - og["def"].map(def_rush) + lg_rush
                    adj_s = og["sr"] - og["def"].map(def_sr) + lg_sr
                    n_eff_p = float(wp.sum())
                    n_eff_r = float(wr.sum())
                    n_eff = float(wn.sum())
                    new_op[t] = shrinkage(float((adj_p * wp).sum() / max(n_eff_p, 1e-6)), n_eff_p, lg_pass, k_epa * 0.65)
                    new_or[t] = shrinkage(float((adj_r * wr).sum() / max(n_eff_r, 1e-6)), n_eff_r, lg_rush, k_epa * 0.45)
                    new_osr[t] = shrinkage(float((adj_s * wn).sum() / max(n_eff, 1e-6)), n_eff, lg_sr, k_sr)
                else:
                    new_op[t], new_or[t], new_osr[t] = lg_pass, lg_rush, lg_sr

                dg = gdf[gdf["def"] == t]
                if len(dg):
                    wp = dg["w_def"] * dg["pass_n"]
                    wr = dg["w_def"] * dg["rush_n"]
                    wn = dg["w_def"] * dg["n"]
                    adj_p = dg["pass_epa"] - dg["off"].map(off_pass) + lg_pass
                    adj_r = dg["rush_epa"] - dg["off"].map(off_rush) + lg_rush
                    adj_s = dg["sr"] - dg["off"].map(off_sr) + lg_sr
                    n_eff_p = float(wp.sum())
                    n_eff_r = float(wr.sum())
                    n_eff = float(wn.sum())
                    new_dp[t] = shrinkage(float((adj_p * wp).sum() / max(n_eff_p, 1e-6)), n_eff_p, lg_pass, k_epa * 0.65)
                    new_dr[t] = shrinkage(float((adj_r * wr).sum() / max(n_eff_r, 1e-6)), n_eff_r, lg_rush, k_epa * 0.45)
                    new_dsr[t] = shrinkage(float((adj_s * wn).sum() / max(n_eff, 1e-6)), n_eff, lg_sr, k_sr)
                else:
                    new_dp[t], new_dr[t], new_dsr[t] = lg_pass, lg_rush, lg_sr

            off_pass, def_pass, off_rush, def_rush, off_sr, def_sr = new_op, new_dp, new_or, new_dr, new_osr, new_dsr

        # Composite ratings per team
        team_ratings = {}
        for t in teams:
            og = gdf[gdf["off"] == t]
            dg = gdf[gdf["def"] == t]
            o_epa = 0.67 * off_pass[t] + 0.33 * off_rush[t]
            d_epa = 0.67 * def_pass[t] + 0.33 * def_rush[t]
            # Blend 75% EPA + 25% Success Rate scaled to EPA units
            o_comp = 0.75 * (o_epa - (0.67 * lg_pass + 0.33 * lg_rush)) + 0.25 * (off_sr[t] - lg_sr) * 0.55
            d_comp = 0.75 * (d_epa - (0.67 * lg_pass + 0.33 * lg_rush)) + 0.25 * (def_sr[t] - lg_sr) * 0.55
            plays_off = float(og["n"].mean()) if len(og) else lg_plays
            plays_def = float(dg["n"].mean()) if len(dg) else lg_plays
            team_ratings[t] = {
                "off_comp": o_comp,
                "def_comp": d_comp,
                "net_comp": o_comp - d_comp,
                "off_epa": o_epa,
                "def_epa": d_epa,
                "off_sr": off_sr[t],
                "def_sr": def_sr[t],
                "plays_off": plays_off,
                "plays_def": plays_def,
                "games": int(len(og)),
                "style": {"pass_share": float((og["pass_n"] * og["w_off"]).sum() / max(((og["pass_n"] + og["rush_n"]) * og["w_off"]).sum(), 1.0)),
                          "pass_n": int(og["pass_n"].sum()), "rush_n": int(og["rush_n"].sum()),
                          "off_pass": off_pass[t] - lg_pass, "off_rush": off_rush[t] - lg_rush,
                          "def_pass": def_pass[t] - lg_pass, "def_rush": def_rush[t] - lg_rush},
            }

        res = {
            "teams": team_ratings,
            "lg_pts": lg_pts,
            "lg_plays": lg_plays,
            "lg_sr": lg_sr,
            "recent_qbs": recent_qbs,
        }
        self._ratings_cache[mw] = res
        return res

    def _margin_rating(self) -> dict[str, Any] | None:
        """The newer margin rating, or None to keep the play-by-play margin. Its quarterback file runs through 2025, so older replays skip it."""
        if self._margin is None:
            self._margin = False
            try:
                state = nfl_rating._state()
                if self.season > state["season"]:
                    pbp, games = self._get_pbp(), advanced.nflverse_games()
                    done = games[(games["season"] == self.season) & games["home_score"].notna()]["week"]
                    week = 1 + int(self.max_week if self.max_week is not None else done.max())
                    seasons = [nfl_rating.dropbacks(advanced.nflverse_pbp(y)) for y in range(state["season"] + 1, self.season)]
                    rating = nfl_rating.NFLRating(games, pd.concat([*seasons, nfl_rating.dropbacks(pbp)]), self.season, week, state)
                    # Only pregame-observed passers with a real QB history;
                    # avoid a receiver's trick pass or a future/ambiguous ID.
                    sub = pbp[pbp["passer_player_id"].notna() & (pbp["week"] < week)]
                    sub = sub[sub["passer_player_id"].isin(rating.qb)]
                    names = quarterback_names(sub[["posteam", "passer_player_id", "passer_player_name"]].drop_duplicates().itertuples(index=False, name=None))
                    hurt: set[str] = set()
                    try:
                        inj = advanced.nflverse_injuries(self.season)
                        hurt = set(inj[(inj["week"] == week - 1) & (inj["position"] == "QB") & inj["report_status"].isin(["Out", "Doubtful"])]["gsis_id"])
                    except Exception:
                        pass
                    full: set[str] = set()
                    try:
                        inj = advanced.nflverse_injuries(self.season)
                        full = set(inj[(inj["week"] == week) & (inj["position"] == "QB") & inj["practice_status"].astype(str).str.startswith("Full")]["gsis_id"])
                    except Exception:
                        pass
                    roles, practice = None, {}
                    try:      # who has been playing, and who practiced this week. Without it the older position table still works.
                        from models import nfl_injuries
                        sn = advanced.nflverse_snap_counts(self.season); sn = sn[sn["week"] < week]
                        if week <= 11: sn = pd.concat([advanced.nflverse_snap_counts(self.season - 1, 86400), sn])
                        roles = nfl_injuries.Roles(sn, config.norm_nfl)
                        lately = advanced.nflverse_injuries(self.season); lately = lately[lately["week"] == week]
                        for t, n, pr in zip(lately["team"], lately["full_name"], lately["practice_status"]):
                            if isinstance(pr, str): practice.setdefault(config.norm_nfl(str(t)), {})[nfl_injuries.key(n)] = pr
                    except Exception as exc:
                        print(f"NFL player roles unavailable: {type(exc).__name__}: {exc}")
                    self._margin = {"roles": roles, "practice": practice, "rating": rating, "names": names, "hurt": hurt, "full": full, "posted": posted_starters()}
            except Exception as exc:   # the older margin still works
                print(f"NFL margin rating unavailable: {type(exc).__name__}: {exc}")
        return self._margin or None

    def _new_margin(self, game: Game, ctx: GameContext, h_nf: str, a_nf: str, now_utc: datetime, details: dict[str, list[dict]] | None = None, research: dict | None = None, starters: list[str] | None = None, parts: dict | None = None) -> tuple[float, dict[str, str]] | None:
        m = self._margin_rating()
        if not m:
            return None
        value, other, who, hurt = {}, {}, {}, {}
        availability_deltas = {}
        for side, nf in ((game.home, h_nf), (game.away, a_nf)):
            inj = ctx.injuries.get(side.abbr, []); miss = {}; listed: dict[str, str] = {}
            for x in inj:
                if (x.get("position") or "").upper() == "QB":
                    pid = str(x.get("player_id") or "")
                    q = pid[5:] if pid.startswith("gsis:") else m["names"].get((nf, qb_name_key(x.get("player") or "")))
                    p = injury_miss_prob(x.get("status"))
                    if p == 0.5 and q in m.get("full", ()): p = QB_FULL_PRACTICE
                    if q: miss[q] = max(miss.get(q, 0.0), p); listed[q] = x.get("player") or "?"
            value[nf], who[side.abbr] = m["rating"].tonight(nf, miss, m["hurt"])
            name = None if config.standalone_predictions() else m.get("posted", {}).get((f"nfl:{game.event_id}", nf))
            pid = m["names"].get((nf, qb_name_key(name))) if name else None
            blocked_name = any(qb_name_key(x.get("player") or "") == qb_name_key(name)
                               and injury_miss_prob(x.get("status")) > .5 for x in inj) if name else False
            by_books = bool(pid and who[side.abbr] and pid != who[side.abbr]
                            and miss.get(pid, 0.0) <= .5 and not blocked_name
                            and now_utc < game.start_utc and game.status == "STATUS_SCHEDULED")
            if by_books:      # three or more books have passing lines on him alone, which usually beats the injury report. Never someone listed out or doubtful.
                change = m["rating"].value(pid) - value[nf]
                value[nf], who[side.abbr] = m["rating"].value(pid), pid
                if starters is not None: starters.append(f"{side.abbr} QB {name} expected to start, going by sportsbooks' player lines ({change * (nfl_rating.BLEND + (1 - nfl_rating.BLEND) * nfl_rating.ELO_QB):+.1f} points)")
            elif research is not None and any(p > 0 for p in miss.values()) and who[side.abbr]:
                try:
                    healthy, _ = m["rating"].tonight(nf, {}, m["hurt"])
                    availability_deltas[nf] = value[nf] - healthy
                except Exception:
                    pass
            q = who[side.abbr]
            if research is not None:
                research.setdefault("qb_inputs", {})[side.abbr] = {
                    "reference_qb_id": q, "reference_qb": name if by_books else next((n.replace(":", ". ").title() for (t, n), known in m["names"].items() if t == nf and known == q), None),
                    "reference_miss_prob": miss.get(q, 0.0) if q else None,
                    "expected_rating_points": round(value[nf], 3),
                    "source": "Passing lines at three or more sportsbooks" if by_books else "Prior quarterback play-by-play and team injury reports",
                    "market_listing_lead": name if name and not by_books and pid != q else None,
                }
            for row in (details or {}).get(side.abbr, []):      # this rating's own price for the quarterback
                if row["position"] == "QB":
                    worth = 0.0
                    if q in listed and listed[q] == row["player"] and miss[q] > 0:
                        sit = m["rating"].tonight(nf, {**miss, q: 1.0}, m["hurt"])[0]
                        worth = max(0.0, (value[nf] - sit) / (1 - miss[q])) if miss[q] < 1 else 0.0
                    row.update(base_impact=round(worth, 3), baked_mult=1.0, applied_pts=round(worth * miss.get(q, 0.0), 3))
            hurt[nf] = []
            others = [x for x in inj if (x.get("position") or "").upper() != "QB"]; roles = m.get("roles")
            if roles is not None and nf in roles.teams:
                other[nf], hurt[nf] = roles.price(nf, others, m.get("practice", {}).get(nf)); new = {r["player"]: r for r in hurt[nf]}
                for row in (details or {}).get(side.abbr, []):      # the page and the simulator show the points we really used
                    if row["position"] != "QB":
                        row.pop("off_impact", None); row.update(new.get(row["player"], {"miss_prob": 0.0, "base_impact": 0.0, "applied_pts": 0.0}))
            else: other[nf] = self._injury_delta(side.abbr, nf, others, set(), now_utc, details=hurt[nf])[0]
        if research is not None and roles is not None:      # the scores-only half can't see injuries either, so it gets the same points
            research["hurt_elo_margin"] = round(other[a_nf] - other[h_nf], 3)
            research["hurt_elo_pieces"] = [(f"{k}_{s}", round(sign * sum(r["applied_pts"] for r in hurt[nf] if (r["position"] in DEF_POS) == (k == "hurtdef")), 3)) for s, sign, nf in (("home", -1, h_nf), ("away", 1, a_nf)) for k in ("hurtoff", "hurtdef")]
        g = self._get_games(); g = g[g["home_score"].notna()]; days = {}
        for nf in (h_nf, a_nf):
            d = g[((g["home_team"] == nf) | (g["away_team"] == nf))]["gameday"]
            days[nf] = (pd.Timestamp(now_utc).tz_convert(config.LOCAL_TZ).tz_localize(None).normalize() - pd.Timestamp(d.max())).days if len(d) else 7
        out = m["rating"].margin(h_nf, a_nf, value[h_nf], value[a_nf], bool(game.neutral_site), days[h_nf] - days[a_nf], nfl_rating.off(days[h_nf]) - nfl_rating.off(days[a_nf]))
        if research is not None and out is not None and availability_deltas:
            research["qb_margin_delta"] = round(availability_deltas.get(h_nf, 0.) - availability_deltas.get(a_nf, 0.), 4)
        if research is not None and out is not None:
            past = {nf: m["rating"].recent(nf) for nf in (h_nf, a_nf)}
            if None not in past.values():      # for the scores-only half of the published number, added in run.py
                research["qb_elo_margin"] = round(nfl_rating.ELO_QB * ((value[h_nf] - past[h_nf]) - (value[a_nf] - past[a_nf])), 3)
                research["qb_elo_sides"] = [round(nfl_rating.ELO_QB * (value[nf] - past[nf]), 3) for nf in (h_nf, a_nf)]
                research.pop("qb_margin_delta", None)      # that experiment would now count the same quarterback twice
        if out is not None and parts is not None:
            try:      # an explanation must never cost us the projection
                rt, rest = m["rating"], nfl_rating.REST * max(-4, min(4, days[h_nf] - days[a_nf])) + nfl_rating.BYE * (nfl_rating.off(days[h_nf]) - nfl_rating.off(days[a_nf]))
                full = {q: n for a, b in (("home_qb_id", "home_qb_name"), ("away_qb_id", "away_qb_name")) if b in g for q, n in zip(g[a], g[b])}
                for (event, nf), name in ({} if config.standalone_predictions() else (m.get("posted") or {})).items():
                    if event == f"nfl:{game.event_id}":
                        pid = m["names"].get((nf, qb_name_key(name)))
                        if pid: full.setdefault(pid, name)
                for (_, short), q in m["names"].items():
                    full.setdefault(q, short.replace(":", ". ").title())
                import how
                now_playing = {t for t in rt.team if rt.starters(t)}; mid = sum(rt.team[t] for t in now_playing) / max(len(now_playing), 1); strength = {t: rt.team[t] for t in now_playing}
                pieces, notes = [("home", 0.0 if game.neutral_site else rt.home), ("rest", rest)], {"rest": how.said(f"{game.away.abbr} had {days[a_nf]} days, {game.home.abbr} had {days[h_nf]}")}
                for s, sign, side, nf in (("home", 1, game.home, h_nf), ("away", -1, game.away, a_nf)):
                    worth = {k: sum(x["applied_pts"] for x in hurt[nf] if (x["position"] in DEF_POS) == (k == "hurtdef")) for k in ("hurtoff", "hurtdef")}; scale = other[nf] / sum(worth.values()) if sum(worth.values()) else 0.0
                    pieces += [(f"team_{s}", sign * (rt.team[nf] - mid)), (f"qb_{s}", sign * value[nf])] + [(f"{k}_{s}", -sign * v * scale) for k, v in worth.items()]
                    recent = {t: rt.recent(t) for t in (h_nf, a_nf)}; step = lambda t: "" if recent[t] is None or abs(value[t] - recent[t]) < 1 else f"a step {'up' if value[t] > recent[t] else 'down'} from who has been starting"
                    name = "".join(how_names(full.get(who[side.abbr]))); w = value[nf]
                    notes.update({f"team_{s}": how.said("results with the quarterback taken out", how.place(strength, nf)), f"qb_{s}": how.said(f"{name + ', ' if name else ''}{abs(w):.1f} points a game {'better' if w >= 0 else 'worse'} than an average passer", step(nf)),
                                  f"hurtoff_{s}": how.said(*how.names(hurt[nf], only=OFF_POS)), f"hurtdef_{s}": how.said(*how.names(hurt[nf], only=DEF_POS))})
                parts.update(pieces=pieces, notes=notes, results="team")
            except Exception as e:
                print(f"NFL breakdown skipped: {e!r}"); parts.clear()
        return None if out is None else (out + other[a_nf] - other[h_nf], who)

    @staticmethod
    def _matchup(teams: dict, home: str, away: str) -> dict | None:
        import matchup
        try:
            style = {t: r["style"] for t, r in teams.items()}; s = lambda k: matchup.column(style, k); c = lambda k: matchup.column(teams, k)
            return matchup.build(home, away, [("Passing", s("off_pass"), s("def_pass")), ("Running", s("off_rush"), s("def_rush")), ("Moving the ball steadily", c("off_sr"), c("def_sr"))],
                                 [("Successful plays", c("off_sr"), True, lambda v: f"{v:.0%}"), ("Successful plays allowed", c("def_sr"), False, lambda v: f"{v:.0%}"), ("How often they pass", s("pass_share"), None, lambda v: f"{v:.0%}"), ("Plays a game", c("plays_off"), None, lambda v: f"{v:.0f}")],
                                 "Adjusted for opponents. Recent games count more.")
        except Exception as e:      # an extra, never a reason to lose the projection
            print(f"NFL matchup skipped: {type(e).__name__}"); return None

    def _rest_delta(self, home_nf: str, away_nf: str, week: int | None) -> tuple[float, dict]:
        """Look up rest days from nflverse schedule and return (home_margin_delta, detail)."""
        g = self._get_games()
        sub = g[(g["home_team"] == home_nf) & (g["away_team"] == away_nf)]
        if week is not None:
            sub_w = sub[sub["week"] == week]
            if len(sub_w):
                sub = sub_w
        if not len(sub):
            return 0.0, {}
        row = sub.iloc[0]
        hr = int(row["home_rest"]) if pd.notna(row.get("home_rest")) else 7
        ar = int(row["away_rest"]) if pd.notna(row.get("away_rest")) else 7
        delta = 0.0
        if hr >= 12:
            delta += 1.1
        elif hr <= 4:
            delta -= 0.4
        if ar >= 12:
            delta -= 1.1
        elif ar <= 4:
            delta += 0.75  # road team on short week penalized more
        return round(delta, 2), {"home_rest": hr, "away_rest": ar, "delta_margin": round(delta, 2)}


    def _build_player_values(self, max_week: int | None = None) -> dict[str, Any]:
        """Walk-forward safe QB EPA value & non-QB snap-share multipliers from nflverse (week <= max_week)."""
        mw = self.max_week if max_week is None else max_week
        if mw in self._player_val_cache:
            return self._player_val_cache[mw]
        qb_val: dict[tuple[str, str], float] = {}   # (team_nf, last_name_lower) -> pts above replacement
        snap_mult: dict[tuple[str, str], float] = {}  # (team_nf, last_name_lower) -> multiplier [0.25, 1.35]
        try:
            if self._player_wk is None:
                self._player_wk = advanced.nflverse_player_week(self.season)
            pw = self._player_wk
            if pw is not None and len(pw):
                if mw is not None and "week" in pw.columns:
                    pw = pw[pw["week"] <= mw]
                qbs = pw[pw["position"] == "QB"] if "position" in pw.columns else pw.iloc[0:0]
                if len(qbs) and "passing_epa" in qbs.columns:
                    for (tm, nm), grp in qbs.groupby(["team", "player_display_name"]):
                        att = float(grp["attempts"].fillna(0).sum()) if "attempts" in grp.columns else 0.0
                        car = float(grp["carries"].fillna(0).sum()) if "carries" in grp.columns else 0.0
                        db = att + car
                        if db < 10:
                            continue
                        p_epa = float(grp["passing_epa"].fillna(0).sum())
                        r_epa = float(grp["rushing_epa"].fillna(0).sum()) if "rushing_epa" in grp.columns else 0.0
                        raw_epa_db = (p_epa + r_epa) / max(db, 1.0)
                        shrunk_epa = shrinkage(raw_epa_db, db, -0.02, 120.0)
                        # Replacement backup QB ~ -0.13 EPA/dropback over ~34 dropbacks * 0.85 damping
                        pts_vor = max(2.0, min(7.5, (shrunk_epa - (-0.13)) * 34.0 * 0.85))
                        last = str(nm).split()[-1].lower() if nm else ""
                        if last:
                            qb_val[(config.norm_nfl(str(tm)), last)] = round(pts_vor, 2)
        except Exception:
            pass
        try:
            if self._snaps is None:
                self._snaps = advanced.nflverse_snap_counts(self.season)
            sn = self._snaps
            if sn is not None and len(sn):
                if mw is not None and "week" in sn.columns:
                    sn = sn[sn["week"] <= mw]
                for (tm, nm, pos), grp in sn.groupby(["team", "player", "position"]):
                    col = "offense_pct" if str(pos).upper() in OFF_POS else "defense_pct"
                    if col not in grp.columns:
                        continue
                    avg_pct = float(grp[col].fillna(0).mean())
                    # Shrink toward 0.65 starter share with k=3 games
                    sh_pct = shrinkage(avg_pct, float(len(grp)), 0.65, 3.0)
                    mult = max(0.25, min(1.35, sh_pct / 0.72))
                    last = str(nm).split()[-1].lower() if nm else ""
                    if last:
                        snap_mult[(config.norm_nfl(str(tm)), last)] = round(mult, 3)
        except Exception:
            pass
        res = {"qb_val": qb_val, "snap_mult": snap_mult}
        self._player_val_cache[mw] = res
        return res

    def _injury_delta(self, team_abbr: str, team_nf: str, inj_list: list[dict],
                      recent_qbs: set[str], now_utc: datetime, details: list[dict] | None = None) -> tuple[float, float, list[str]]:
        """Return (margin_penalty_pts, total_penalty_pts, notable_flags) for one team.

        details, when given, collects what each listed player was worth, so the simulator never prices him a second time."""
        cap = load_quant_defaults()["injuries"]["team_adjustment_cap"]["NFL"]
        pvals = self._build_player_values()
        qb_vals = pvals["qb_val"]
        snap_mults = pvals["snap_mult"]
        pen = 0.0
        tot_delta = 0.0  # negative for offensive injuries, positive for defensive injuries
        ol_out = 0
        db_out = 0
        notes = []

        for item in inj_list:
            mp = injury_miss_prob(item.get("status"))
            if mp <= 0:
                continue
            pos = (item.get("position") or "").upper()
            name = item.get("player") or "?"
            status = item.get("status") or ""
            row = {"player": name, "position": pos, "status": status, "miss_prob": round(mp, 3), "base_impact": 0.0, "baked_mult": 1.0, "applied_pts": 0.0}
            if details is not None:
                details.append(row)

            # Check if injury is long-term / already baked into recent ratings
            baked_mult = 1.0
            if status in ("Injured Reserve", "IR", "PUP", "Suspension"):
                dt_str = item.get("date")
                if dt_str:
                    try:
                        idt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                        if (now_utc - idt).days >= 14:
                            baked_mult = 0.20
                    except ValueError:
                        baked_mult = 0.35
                else:
                    baked_mult = 0.35

            if pos == "QB":
                # Check if this QB actually played recently (match last name in recent_qbs)
                last = name.split()[-1].lower() if name else ""
                was_recent = any(last and last in qb for qb in recent_qbs)
                if not was_recent:
                    continue  # backup QB or already out for weeks
                qb_base = qb_vals.get((team_nf, last), POS_VALUE["QB"])
                val = qb_base * mp
                row.update(base_impact=round(qb_base, 3), applied_pts=round(val, 3))
                pen += val
                tot_delta -= val * 0.50
                notes.append(f"{team_abbr} QB {name} ({status}: -{val:.1f}pts)")
            else:
                base_v = POS_VALUE.get(pos, 0.15)
                last = name.split()[-1].lower() if name else ""
                sm = snap_mults.get((team_nf, last), 1.0)
                val = base_v * sm * mp * baked_mult
                row.update(base_impact=round(base_v * sm, 3), baked_mult=baked_mult, applied_pts=round(val, 3))
                pen += val
                # Offensive injuries reduce own scoring; defensive injuries increase opponent scoring
                if pos in OFF_POS:
                    tot_delta -= val * 0.35
                elif pos in DEF_POS:
                    tot_delta += val * 0.35
                if mp >= 0.75 and baked_mult > 0.5:
                    if pos in OL_POS:
                        ol_out += 1
                    elif pos in DB_POS:
                        db_out += 1
                if mp >= 0.45 and base_v >= 0.60 and baked_mult > 0.5:
                    notes.append(f"{team_abbr} {pos} {name} ({status})")

        # Non-linear unit stacking
        if ol_out >= 2:
            pen += 0.45 * (ol_out - 1)
        if db_out >= 2:
            pen += 0.45 * (db_out - 1)

        pen = min(pen, cap)
        tot_delta = max(-cap * 0.5, min(cap * 0.5, tot_delta))
        return round(pen, 2), round(tot_delta, 2), notes[:4]

    def project_raw(self, game: Game, ctx: GameContext) -> Projection:
        ratings = self.build_ratings()
        h_nf = config.norm_nfl(game.home.abbr)
        a_nf = config.norm_nfl(game.away.abbr)
        teams = ratings["teams"]
        hr = teams.get(h_nf)
        ar = teams.get(a_nf)
        if not hr or not ar:
            return Projection(game.sport, game.event_id, self.name, notes=["missing nflverse ratings"])

        lg_pts = ratings["lg_pts"]
        lg_plays = ratings["lg_plays"]

        # Expected plays per team (50% regressed toward league mean)
        h_plays = 0.5 * (0.5 * (hr["plays_off"] + ar["plays_def"])) + 0.5 * lg_plays
        a_plays = 0.5 * (0.5 * (ar["plays_off"] + hr["plays_def"])) + 0.5 * lg_plays

        # Expected EPA/play scaled to points (0.85 damping)
        h_epa = hr["off_comp"] + ar["def_comp"]
        a_epa = ar["off_comp"] + hr["def_comp"]
        h_pts = lg_pts + h_epa * h_plays * 0.85
        a_pts = lg_pts + a_epa * a_plays * 0.85

        # HFA + altitude
        hfa = 0.0 if game.neutral_site else config.SPORTS["nfl"].home_adv_pts
        if not game.neutral_site and h_nf == "DEN":
            hfa += 0.5
        h_pts += 0.5 * hfa
        a_pts -= 0.5 * hfa

        # Rest / short week
        rest_d, rest_info = self._rest_delta(h_nf, a_nf, game.week)
        h_pts += 0.5 * rest_d
        a_pts -= 0.5 * rest_d

        # Injuries (pre-distribution)
        now_utc = game.start_utc or datetime.now(timezone.utc)
        h_det: list[dict] = []; a_det: list[dict] = []
        h_inj_pen, h_tot_pen, h_notes = self._injury_delta(
            game.home.abbr, h_nf, ctx.injuries.get(game.home.abbr, []),
            ratings["recent_qbs"].get(h_nf, set()), now_utc, details=h_det,
        )
        a_inj_pen, a_tot_pen, a_notes = self._injury_delta(
            game.away.abbr, a_nf, ctx.injuries.get(game.away.abbr, []),
            ratings["recent_qbs"].get(a_nf, set()), now_utc, details=a_det,
        )
        margin_inj_delta = a_inj_pen - h_inj_pen
        total_inj_delta = h_tot_pen + a_tot_pen

        proj_margin = (h_pts - a_pts) + margin_inj_delta
        weight_research = {}
        starters: list[str] = []
        how_parts: dict = {}
        newer = self._new_margin(game, ctx, h_nf, a_nf, now_utc, {game.home.abbr: h_det, game.away.abbr: a_det}, research=weight_research, starters=starters, parts=how_parts)
        if newer:
            proj_margin = newer[0]
        qb_total, sides = {}, weight_research.get("qb_elo_sides") if newer else None
        if sides:      # tonight's starters against the recent ones, however long the usual one has been out. Replaces the injury list's quarterback penalty.
            qb_total = {s: round(nfl_rating.total_change(x / nfl_rating.ELO_QB), 3) for s, x in zip(("home", "away"), sides)}
            h_tot_pen, a_tot_pen = (self._injury_delta(side.abbr, nf, [x for x in ctx.injuries.get(side.abbr, []) if (x.get("position") or "").upper() != "QB"], set(), now_utc)[1] for side, nf in ((game.home, h_nf), (game.away, a_nf)))
            total_inj_delta = h_tot_pen + a_tot_pen + sum(qb_total.values())
        proj_total = (h_pts + a_pts) + total_inj_delta
        if how_parts:
            import how
            try:      # what moves the total: each side's plays, by how many points they usually add or give up
                c = lambda k: {t: r[k] for t, r in teams.items()}
                for s, t, det in (("home", h_nf, h_det), ("away", a_nf, a_det)):
                    how_parts["notes"].update({f"attack_{s}": how.said("points added per play", how.place(c("off_comp"), t)), f"defense_{s}": how.said("points allowed per play", how.place(c("def_comp"), t, False)), f"missing_{s}": how.said(*[x["player"] for x in det if not qb_total and x["position"] == "QB" and x["applied_pts"] >= 1][:1], *how.names(det))})
                how_parts["total"] = {"start": 2 * lg_pts, "pieces": [("attack_home", hr["off_comp"] * h_plays * .85), ("attack_away", ar["off_comp"] * a_plays * .85), ("defense_home", hr["def_comp"] * a_plays * .85), ("defense_away", ar["def_comp"] * h_plays * .85), ("missing_home", h_tot_pen), ("missing_away", a_tot_pen)] + [(f"qb_{s}", v) for s, v in qb_total.items()]}
            except Exception as e:
                print(f"NFL total breakdown skipped: {type(e).__name__}")

        # Outdoor weather (pre-distribution)
        pre_weather_total = proj_total
        wx = nfl_weather_delta(ctx.weather)
        proj_total += wx["delta_total"]
        if how_parts.get("total"): how_parts["total"]["pieces"].append(("weather", wx["delta_total"])); how_parts["notes"]["weather"] = {"text": str(wx.get("note") or "")[:1].upper() + str(wx.get("note") or "")[1:] + "."} if wx.get("applied") else {}
        sigma_tot_mult = wx["sigma_total_mult"]

        # Clamp to sensible NFL range
        proj_total = max(28.0, min(68.0, proj_total))
        proj_h = 0.5 * (proj_total + proj_margin)
        proj_a = 0.5 * (proj_total - proj_margin)

        # Discrete key-number distribution for ML win probability
        m_pmf = nfl_margin_pmf(proj_margin)
        w, p, l = settle_moneyline(m_pmf, "nfl")
        ml_home = conditional_win_prob(w, l)

        pressure_research = None
        try:
            from models.nfl_pressure import weekly_pressure, ratings as pressure_ratings, effects, ol_penalty
            if isinstance(game.week, int) and 5 <= game.week <= 23:
                wk = game.week
                if wk not in self._pressure_cache:
                    prior_pbp = self._get_pbp()
                    prior_pbp = prior_pbp[prior_pbp["week"] < wk]
                    self._pressure_cache[wk] = pressure_ratings(weekly_pressure(prior_pbp), self.season, wk)
                pressure_research = effects(self._pressure_cache[wk], h_nf, a_nf, ol_penalty(h_det), ol_penalty(a_det))
        except Exception:
            pass  # research must never interrupt the live projection
        notes = starters + h_notes + a_notes
        if wx["applied"] and abs(wx["delta_total"]) >= 0.5:
            notes.append(f"wx: {wx['note']}")

        return Projection(
            sport=game.sport,
            event_id=game.event_id,
            model_name=self.name,
            proj_margin_home=round(proj_margin, 2),
            proj_total=round(proj_total, 2),
            home_win_prob=round(ml_home, 4),
            proj_home_score=round(proj_h, 2),
            proj_away_score=round(proj_a, 2),
            sigma_total_mult=sigma_tot_mult,
            confidence=min(1.0, min(hr["games"], ar["games"]) / 10.0),
            adjustments={
                "epa": {
                    game.home.abbr: round(hr["net_comp"], 4),
                    game.away.abbr: round(ar["net_comp"], 4),
                },
                "hfa": hfa,
                "margin_source": "rating" if newer else "play_by_play",
                "how": how_parts or None,
                "matchup": self._matchup(ratings["teams"], h_nf, a_nf),
                "internal_weight_research": weight_research,
                "home_injury_details": h_det, "away_injury_details": a_det,
                "rest": rest_info,
                "injuries": {
                    game.home.abbr: {"penalty_pts": h_inj_pen, "flags": h_notes},
                    game.away.abbr: {"penalty_pts": a_inj_pen, "flags": a_notes},
                    "net_home_margin_delta": round(margin_inj_delta, 2),
                },
                "weather": wx,
                "shared_total": {"pieces": [("weather", wx["delta_total"])] + [(f"qb_{s}", v) for s, v in qb_total.items()], "delta": wx["delta_total"] + sum(qb_total.values())},
                "football_research": {"pre_weather_total": pre_weather_total, "baseline_weather_delta": wx["delta_total"],
                                      "home": hr.get("style"), "away": ar.get("style"), "home_plays": h_plays, "away_plays": a_plays,
                                      "home_games": hr["games"], "away_games": ar["games"], "pressure": pressure_research},
            },
            notes=notes,
            data_quality=ctx.data_quality.to_dict(),
        )
