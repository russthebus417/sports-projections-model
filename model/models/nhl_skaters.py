"""What each missing NHL skater is worth, in goals, from his ice time and points.

research/nhl_skater_value.py, box scores 2018-26: fitted on 2018-22, the same rule cut the squared error on 3,760 later games by 0.021 (90% range 0.005 to 0.038),
better in 3 of 4 seasons, and the older and newer seasons gave the same size (1.00 and 1.09 times it). In games it moved by 0.3 goals or more the average miss fell from
1.98 to 1.93. Hockey is mostly luck, so that is small but real. It replaced on-ice/off-ice numbers, which had not shown a clear gain.

A man counts by the share of the season he has played, because our team ratings cover the whole season: someone out since October costs nothing extra.
"""
from __future__ import annotations
import math
from models.ice_diamond_context import name_key

MINUTES, POINTS = 0.07, 0.135            # margin goals for 10 extra minutes a game, and for a point a game above a fourth-liner
TOTAL, USUAL = 0.10, 0.6                 # total goals for a point a game missing, beyond what an ordinary team is missing
AVERAGE, LOW, SPARE = {"F": .50, "D": .33}, {"F": .22, "D": .17}, {"F": 11.0, "D": 15.0}      # points a game, a replacement's points, a replacement's minutes
CAP = 1.0


def rows(df) -> dict:
    """MoneyPuck season file -> {team: {name: [player]}}, all situations, skaters only."""
    need = {"name", "team", "position", "situation", "games_played", "icetime", "I_F_points"}
    if not need.issubset(df.columns): return {}
    out: dict = {}
    for r in df[df["situation"] == "all"].to_dict("records"):
        p = str(r["position"]).upper(); kind = "D" if p == "D" else "F" if p in ("C", "L", "R", "LW", "RW", "F") else None
        if kind: out.setdefault(str(r["team"]).upper(), {}).setdefault(name_key(r["name"]), []).append({"kind": kind, "gp": float(r["games_played"]), "toi": float(r["icetime"]) / 60, "points": float(r["I_F_points"])})
    return out


def price(roster: dict, team_games: float, listed: list[dict], chance) -> dict:
    """margin: goals the team loses. total: goals off the total. players: one row for each listed skater who may miss."""
    out, margin, points, seen = [], 0.0, 0.0, set()
    for x in listed or []:
        p = chance(x.get("status")); k = name_key(x.get("player") or ""); pos = str(x.get("position") or "").upper()
        if not k or pos in ("G", "GOALIE") or not p or p <= 0 or k in seen: continue
        seen.add(k); row = {"player": x["player"], "position": pos, "status": x.get("status") or "", "miss_prob": p, "base_impact": 0.0, "baked_mult": 1.0, "applied_pts": 0.0, "off_impact": 0.0, "def_impact": 0.0, "source": "Not matched to this season's stats"}
        out.append(row); hit = roster.get(k) or []
        if len(hit) != 1 or not team_games or team_games < 12: continue
        m = hit[0]
        if m["gp"] < 5 or not all(math.isfinite(m[c]) for c in ("gp", "toi", "points")): row["source"] = "Fewer than 5 games this season"; continue
        share = min(1.0, m["gp"] / team_games); kind = m["kind"]; rate = (m["points"] + 15 * AVERAGE[kind]) / (m["gp"] + 15); over = max(0.0, rate - LOW[kind]); extra = max(0.0, m["toi"] / m["gp"] - SPARE[kind]) / 10
        v = share * (MINUTES * extra + POINTS * over); margin += p * v; points += p * share * over
        row.update(base_impact=round(v, 3), applied_pts=round(p * v, 3), off_impact=round(v / 2, 3), def_impact=round(v / 2, 3), games_share=round(share, 2), minutes=round(m["toi"] / m["gp"], 1), points_per_game=round(m["points"] / m["gp"], 2), source="Ice time and points this season")
    return {"margin": round(min(CAP, margin), 4), "total": round(min(CAP / 2, TOTAL * max(0.0, points - USUAL)), 4), "players": out}
