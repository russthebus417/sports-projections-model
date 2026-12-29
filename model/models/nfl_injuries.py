"""What each missing NFL player (quarterbacks aside) is worth, from his role and how much better he is than the man behind him.

research/nfl_injury_value.py: fitted on 2014-20 and judged on 2021-26 it cut the squared error of the published margin by 1.1 (90% range 0.3 to 1.9),
better in 5 of 6 seasons. It replaced a table of guesses by position. The numbers here are refitted on all 3,471 games.
 * ROLE: points for a full-time player, counting only the part of his snaps still inside the last ten games our rating learned from. Someone out for
   two months costs almost nothing, because the rating already saw the team without him.
 * PAY: extra points for each percent of the salary cap he earns above his likely replacements. Pay stands in for quality.
Position made no reliable difference once role and pay were counted.
"""
from __future__ import annotations
import csv, gzip, io, json, re, unicodedata
from functools import lru_cache
from pathlib import Path
import numpy as np
import pandas as pd

ROLE, PAY, FLOOR, TOP, CAP = 0.52, 0.163, 0.35, 25.0, 10.0
GROUP = {"T": "OT", "OT": "OT", "LT": "OT", "RT": "OT", "G": "IOL", "OG": "IOL", "C": "IOL", "OL": "IOL", "WR": "WR", "TE": "TE", "RB": "RB", "FB": "RB", "HB": "RB", "DE": "EDGE", "EDGE": "EDGE", "OLB": "EDGE",
         "DT": "DT", "NT": "DT", "DL": "DT", "LB": "LB", "ILB": "LB", "MLB": "LB", "CB": "CB", "DB": "CB", "S": "S", "FS": "S", "SS": "S"}
OFFENSE = {"OT", "IOL", "WR", "TE", "RB"}
STARTERS = {"OT": 2, "IOL": 3, "WR": 3, "TE": 1, "RB": 1, "EDGE": 2, "DT": 2, "LB": 2, "CB": 2, "S": 2}
# How often players with a real role sat, final reports 2014-26: doubtful 99% of 1,460; questionable 31% of 13,051, by practice below.
DOUBTFUL, QUESTIONABLE = 0.97, {"full": 0.15, "limited": 0.28, "did not": 0.55, "": 0.30}
STATE = Path(__file__).with_name("nfl_pay.json")      # python -m models.nfl_injuries players.csv historical_contracts.csv.gz snaps.csv ...


def key(name) -> str:
    """'Wydett Williams Jr.' and 'Wydett Williams' are one man."""
    w = re.sub(r"[^a-z ]", "", unicodedata.normalize("NFKD", str(name or "").replace("-", " ")).encode("ascii", "ignore").decode().lower()).split()
    while w and w[-1] in ("jr", "sr", "ii", "iii", "iv", "v"): w.pop()
    return "".join(w)


def sits(status, practice="") -> float:
    """Chance a listed player misses the game."""
    s = str(status or "").strip().lower().replace("-", " ")
    if s in ("out", "injured reserve", "ir", "pup", "suspension", "suspended", "non football injury", "physically unable to perform"): return 1.0
    if s == "doubtful": return DOUBTFUL
    if s in ("questionable", "day to day", "game time decision"): return next(v for k, v in QUESTIONABLE.items() if str(practice or "").lower().startswith(k))
    return 0.0


@lru_cache(None)
def _state() -> dict:
    try: return json.loads(STATE.read_text())
    except (OSError, ValueError): return {}


class Roles:
    """Every player's share of the snaps in his team's last ten games. `snaps`: nflverse snap counts, this season (and last, early on)."""
    def __init__(self, snaps: pd.DataFrame, norm=lambda t: t, state: dict | None = None):
        state = _state() if state is None else state; self.pay, self.espn = state.get("pay", {}), state.get("espn", {}); self.teams: dict[str, dict] = {}
        s = snaps.assign(g=snaps["position"].map(GROUP), team=snaps["team"].map(lambda t: norm(str(t)))); s = s[s["g"].notna()]
        s = s.assign(pct=np.where(s["g"].isin(OFFENSE), s["offense_pct"], s["defense_pct"])); s["pct"] = s["pct"].fillna(0.0)
        for t, x in s.groupby("team"):
            games = sorted(set(zip(x["season"], x["week"])))[-10:]; last = games[-1][0]
            w = np.array([0.5 ** ((len(games) - 1 - i) / 6) * (0.6 if g[0] < last else 1) for i, g in enumerate(games)]); w = dict(zip(games, w / w.sum())); men: dict[str, dict] = {}
            for se, wk, p, n, g, v in zip(x["season"], x["week"], x["pfr_player_id"], x["player"], x["g"], x["pct"]):
                if (se, wk) in w: men.setdefault(str(p), {"name": n, "rows": []})["rows"].append((se, wk, g, float(v)))
            for p, m in men.items():
                r = sorted(m.pop("rows")); mine = [v for se, _, _, v in r if v > 0 and se == last] or [v for *_, v in r if v > 0]; mine = mine[-6:]
                m.update(group=r[-1][2], lately=any(v > 0 and (se, wk) in games[-3:] for se, wk, _, v in r), role=(sum(mine) + 0.3) / (len(mine) + 1) if mine else 0.0, recent=sum(w[(se, wk)] * v for se, wk, _, v in r), pay=max(FLOOR, min(TOP, self.pay.get(p, FLOOR))))
            self.teams[t] = men

    def find(self, team: str, player_id, name) -> str | None:
        men = self.teams.get(team, {}); p = self.espn.get(str(player_id or "").removeprefix("espn:"))
        if p in men: return p
        same = [q for q, m in men.items() if key(m["name"]) == key(name)]
        return same[0] if len(same) == 1 else None

    def price(self, team: str, listed: list[dict], practice: dict[str, str] | None = None) -> tuple[float, list[dict]]:
        """(points the team loses, one row for each listed player who may miss)."""
        men, out, rows = self.teams.get(team, {}), {}, []
        for x in listed:
            p = sits(x.get("status"), (practice or {}).get(key(x.get("player")), ""))
            if p > 0: out[id(x)] = (p, self.find(team, x.get("player_id"), x.get("player")))
        gone = {q for p, q in out.values() if q and p >= 0.5}
        spare = {}
        for g, n in STARTERS.items():
            fit = sorted((m for q, m in men.items() if m["group"] == g and m["lately"] and q not in gone), key=lambda m: -m["recent"])[n:n + 2]; spare[g] = float(np.mean([m["pay"] for m in fit])) if fit else FLOOR
        for x in listed:
            if id(x) not in out: continue
            p, q = out[id(x)]; row = {"player": x.get("player") or "?", "position": (x.get("position") or "").upper(), "status": x.get("status") or "", "miss_prob": round(p, 3), "base_impact": 0.0, "baked_mult": 1.0, "applied_pts": 0.0, "source": "No recent snaps, so our rating already plays without him"}
            if q:
                m = men[q]; fresh = float(min(m["recent"], m["role"])); over = float(max(0.0, m["pay"] - spare[m["group"]])); v = fresh * (ROLE + PAY * over)
                row.update(base_impact=round(v, 3), applied_pts=round(p * v, 3), snap_share=round(m["role"], 3), recent_share=round(float(m["recent"]), 3), pay_over_backup=round(over, 2), source="Recent snaps, and pay compared with his backups")
            rows.append(row)
        total = sum(r["applied_pts"] for r in rows)
        return round(min(CAP, total), 3), rows


def build(players: str, contracts: str, snaps: list[str]) -> dict:
    """The pay file. Cap share when he last signed, for everyone in these seasons' snap counts."""
    seen = {r["pfr_player_id"] for f in snaps for r in csv.DictReader(open(f, encoding="utf-8"))}; who = [r for r in csv.DictReader(open(players, encoding="utf-8")) if r.get("pfr_id") in seen]
    g2p = {r["gsis_id"]: r["pfr_id"] for r in who if r.get("gsis_id")}; pay: dict[str, tuple] = {}
    for r in csv.DictReader(io.TextIOWrapper(gzip.open(contracts), encoding="utf-8")):
        try: p, y, a = g2p[r["gsis_id"]], float(r["year_signed"]), float(r["apy_cap_pct"]) * 100
        except (KeyError, ValueError): continue
        if p not in pay or y >= pay[p][0]: pay[p] = (y, a)
    return {"pay": {p: round(a, 2) for p, (_, a) in sorted(pay.items()) if a > FLOOR}, "espn": {str(int(float(r["espn_id"]))): r["pfr_id"] for r in who if r.get("espn_id")}}


if __name__ == "__main__":
    import sys
    STATE.write_text(json.dumps(build(sys.argv[1], sys.argv[2], sys.argv[3:]), separators=(",", ":"))); print(STATE, STATE.stat().st_size)
