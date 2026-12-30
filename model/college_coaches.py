"""College football head coaches: a small rating for each man, and a charge when a stand-in runs the team in a bowl.

Rating: how far his teams beat our number in EARLIER seasons, pulled toward zero (30 games of doubt), times WEIGHT. On 2022-26 it followed the coach, not the school.
Stand-in: the regular coach left or was fired and somebody else has the team for the bowl. Tests and results: model/research/cfb_coaches.py and the README.
Who coaches whom comes from SportsDataverse (CC BY 4.0), checked every few hours. If that fails the last table is kept for a week, then nothing is counted.
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

import how
from college_outs import bowl
from data import http

URL = "https://raw.githubusercontent.com/sportsdataverse/cfbfastR-cfb-data/main/data/cfb_coach_seasons.csv"
SEED = Path(__file__).with_name("models") / "college_coaches_seed.json"
WEIGHT, DOUBT, LEAST, STAND_IN = .2, 30, 10, 2.0
FRESH, KEEP = 6 * 3600, 7 * 86400
FEW, MANY = 1, 8        # a bowl stand-in has coached at most one game this season; the man he replaced coached most of them


def plain(s) -> str:
    return " ".join(re.sub(r"[^a-z0-9&()]+", " ", unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower().replace("'", "")).split())


def table(text: str, season: int) -> dict[str, list]:
    """{school: [regular coach, bowl stand-in or None]} from the season file."""
    by: dict[str, list] = {}
    for x in csv.DictReader(io.StringIO(text)):
        if x.get("season") == str(season) and x.get("school") and x.get("coach"): by.setdefault(x["school"], []).append((int(x.get("games") or 0), x["coach"]))
    out = {}
    for school, men in by.items():
        men.sort(key=lambda m: -m[0]); new = [m for m in men[1:] if m[0] <= FEW]
        out[school] = [men[0][1], new[0][1] if len(new) == 1 and men[0][0] >= MANY else None]
    return out


def refresh(saved: dict | None, season: int, now: datetime, get=http.get) -> dict:
    saved = saved if isinstance(saved, dict) and saved.get("season") == season else {}
    if now.timestamp() - saved.get("at", 0) < FRESH: return saved
    try:
        rows = table(get(URL, timeout=8, as_json=False).decode("utf-8"), season)
        if len(rows) < 100: raise ValueError(f"only {len(rows)} schools")
        return {"season": season, "at": now.timestamp(), "schools": rows}
    except Exception as e:
        print(f"WARNING: college coaches not refreshed: {e!r}"); return saved if now.timestamp() - saved.get("at", 0) < KEEP else {}


def school(name: str, schools) -> str | None:
    """'Texas State Bobcats' is Texas State, not Texas: the longest school that starts the team's full name."""
    full = plain(name); fit = [s for s in schools if full == plain(s) or full.startswith(plain(s) + " ")]
    return max(fit, key=lambda s: len(plain(s))) if fit else None


def rating(coach: str, season: int, seed: dict) -> float:
    past = [v for y, v in (seed.get(coach) or {}).items() if int(y) < season]; n = sum(v[1] for v in past)
    return WEIGHT * sum(v[0] for v in past) / (n + DOUBT) if n >= LEAST else 0.


def attach(state: dict, games: list[dict], season: int, now: datetime, get=http.get) -> None:
    """Puts each team's coach on its game, before the number is made."""
    state["coaches"] = refresh(state.get("coaches"), season, now, get); schools = state["coaches"].get("schools") or {}
    seed = json.loads(SEED.read_text())["coaches"] if schools else {}
    for g in games:
        g["coaches"] = {}
        for s in ("home", "away"):
            row = schools.get(school(g[s].get("name"), schools))
            if row: g["coaches"][s] = {"name": row[0], "rating": round(rating(row[0], season, seed), 2), "stand_in": row[1] if bowl(g) else None}


def pieces(g: dict) -> tuple[list, dict]:
    """Margin pieces toward the home team. A stand-in gets the charge and not the regular coach's rating."""
    out, notes = [], {}
    for s, sign in (("home", 1), ("away", -1)):
        c = (g.get("coaches") or {}).get(s)
        if not c: continue
        v = -STAND_IN if c["stand_in"] else c["rating"]
        if abs(v) < .05: continue
        out.append((f"coach_{s}", sign * v))
        notes[f"coach_{s}"] = how.said(f"{c['stand_in']} is filling in for {c['name']}") if c["stand_in"] else how.said(f"{c['name']}’s past teams did {'better' if v > 0 else 'worse'} than our numbers expected")
    return out, notes
