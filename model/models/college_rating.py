"""College football and men's college basketball ratings from final scores.

Every team gets a margin rating and a scoring rating, solved together each day by ridge regression so that schedule
strength is accounted for. Recent games count more, and each season starts from most of last season's rating.
Teams with only a few games against listed opponents (lower divisions) share one rating.
Settings were chosen on football through 2024 and basketball through 2024-25. See README for later seasons against the line.
"""
from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import pandas as pd

BASE = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
FILES = {"ncaaf": BASE + "espn_cfb_schedules/cfb_schedule_{season}.csv",
         "ncaab": BASE + "espn_mens_college_basketball_schedules/mbb_schedule_{season}.csv"}
SET = {"ncaaf": dict(half=200., lam_m=2.5, lam_t=8., carry_m=.92, carry_t=.5, clip=50., home=2.3, few=6),
       "ncaab": dict(half=110., lam_m=2., lam_t=6., carry_m=.95, carry_t=.6, clip=40., home=3.4, few=10, lam_start=4.5)}
STATE = Path(__file__).with_name("college_state.json")      # ratings at the end of the last finished season
OTHER = "0"                                                   # the shared lower-division rating
MU_WEIGHT = 60.0


def season_for(sport: str, day) -> int:
    """File season: football by its autumn, basketball by the year it ends."""
    return (day.year if day.month >= 8 else day.year - 1) if sport == "ncaaf" else (day.year + 1 if day.month >= 9 else day.year)


def tidy(sport: str, d: pd.DataFrame) -> pd.DataFrame:
    """Finished games: gid, season, day (Eastern), h, a (ESPN team ids), hs, as_, neutral, names."""
    if sport == "ncaaf":
        d = d[d["status"].eq("STATUS_FINAL")]
        c = dict(when="game_date", hn="home_team", an="away_team")
    else:
        d = d[d["status_type_completed"].astype(str).str.lower().eq("true") & ~d["status_type_name"].astype(str).str.contains("CANCEL|POSTPON|FORFEIT")]
        c = dict(when="date", hn="home_display_name", an="away_display_name")
    out = pd.DataFrame({"gid": d["game_id"].astype(str), "season": d["season"].astype(int),
                        "start": pd.to_datetime(d[c["when"]], utc=True, format="ISO8601"),
                        "h": d["home_id"].astype(int).astype(str), "a": d["away_id"].astype(int).astype(str),
                        "hn": d[c["hn"]], "an": d[c["an"]], "hab": d["home_abbreviation"], "aab": d["away_abbreviation"],
                        "hs": pd.to_numeric(d["home_score"], errors="coerce"), "as_": pd.to_numeric(d["away_score"], errors="coerce"),
                        "neutral": d["neutral_site"].astype(str).str.lower().eq("true")}).dropna(subset=["hs", "as_"])
    out = out[(out["hs"] + out["as_"]) > 0].drop_duplicates("gid").sort_values(["start", "gid"]).reset_index(drop=True)
    out["day"] = out["start"].dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    return out


def _listed(sport: str, g: pd.DataFrame, prior: dict) -> set[str]:
    """Teams with their own rating. Early in a season, last year's list still counts."""
    n = pd.concat([g["h"], g["a"]]).value_counts()
    return set(n.index[n >= SET[sport]["few"]]) | {t for t in prior.get("m", {}) if t in n.index}


class CollegeRating:
    def __init__(self, sport: str, games: pd.DataFrame, before: str, prior: dict | None = None, start: dict | None = None):
        """games: this season's finished games; only those before the given day (YYYY-MM-DD) are used.
        start: margin ratings to begin from where known (college_rosters.py); other teams begin from last season."""
        s = SET[sport]; prior = prior or {}; g = games[games["day"] < before]
        self.sport, self.set = sport, s
        self.prior_games = g[["gid", "h", "a", "start"]].sort_values("start", ascending=False)
        keep = _listed(sport, g, prior); H = g["h"].where(g["h"].isin(keep), OTHER); A = g["a"].where(g["a"].isin(keep), OTHER)
        use = ~((H == OTHER) & (A == OTHER)); g, H, A = g[use], H[use], A[use]
        T = sorted(set(H) | set(A) | set(prior.get("m", {})) | {OTHER}); ix = {t: i for i, t in enumerate(T)}; n = len(T)
        pm = np.array([prior.get("m", {}).get(t, np.nan) for t in T]); pt = np.array([prior.get("t", {}).get(t, 0.) for t in T])
        low = prior.get("m", {}).get(OTHER, 0.); pm = np.where(np.isnan(pm), low * .6, pm) * s["carry_m"]; pt = pt * s["carry_t"]
        if start: pm = np.array([start.get(t, v) for t, v in zip(T, pm)])
        h, a = H.map(ix).values.astype(int), A.map(ix).values.astype(int)
        age = (pd.Timestamp(before) - pd.to_datetime(g["day"])).dt.days.values; w = .5 ** (age / s["half"])
        margin = np.clip((g["hs"] - g["as_"]).values.astype(float), -s["clip"], s["clip"]); total = (g["hs"] + g["as_"]).values.astype(float)
        home = s["home"] * (~g["neutral"].values)
        M = np.zeros((n, n)); np.add.at(M, (h, h), w); np.add.at(M, (a, a), w); X = M.copy()
        np.add.at(M, (h, a), -w); np.add.at(M, (a, h), -w); np.add.at(X, (h, a), w); np.add.at(X, (a, h), w)
        r = w * (margin - home - (pm[h] - pm[a]))
        m = pm + np.linalg.solve(M + np.eye(n) * (s.get("lam_start", s["lam_m"]) if start else s["lam_m"]), np.bincount(h, r, n) - np.bincount(a, r, n))
        mu0 = prior.get("mu", {"ncaaf": 54., "ncaab": 148.}[sport])
        self.mu = float((mu0 * MU_WEIGHT + (w * (total - pt[h] - pt[a])).sum()) / (MU_WEIGHT + w.sum()))
        r = w * (total - self.mu - pt[h] - pt[a])
        t = pt + np.linalg.solve(X + np.eye(n) * s["lam_t"], np.bincount(h, r, n) + np.bincount(a, r, n))
        self.m, self.t = dict(zip(T, m)), dict(zip(T, t))
        self.games = pd.concat([H, A]).value_counts().to_dict()

    def predict(self, home: str, away: str, neutral: bool = False) -> tuple[float, float]:
        """Expected home margin and total points."""
        f = lambda d, x: d.get(str(x), d[OTHER])
        return (float(f(self.m, home) - f(self.m, away) + (0 if neutral else self.set["home"])),
                float(self.mu + f(self.t, home) + f(self.t, away)))

    def why(self, home: str, away: str, neutral: bool = False, skip=frozenset()) -> tuple[list, float, list]:
        """predict(), split up. Half of a team's margin rating and half of its scoring rating is its offense; the rest is its defense."""
        real = [x for x in self.m if x != OTHER]; mid = lambda d: sum(d[x] for x in real) / max(len(real), 1); mm, mt = mid(self.m), mid(self.t); margin, total = [("home", 0. if neutral else self.set["home"])], []
        for s, sign, x in (("home", 1, home), ("away", -1, away)):
            a, b = self.m.get(str(x), self.m[OTHER]) - mm, self.t.get(str(x), self.t[OTHER]) - mt
            margin += [(f"attack_{s}", sign * (a + b) / 2), (f"defense_{s}", sign * (a - b) / 2)]; total += [(f"attack_{s}", (a + b) / 2), (f"defense_{s}", (b - a) / 2)]
        return margin, self.mu + 2 * mt, total

    def state(self) -> dict:
        return {"mu": round(self.mu, 2), "m": {k: round(float(v), 2) for k, v in self.m.items()}, "t": {k: round(float(v), 2) for k, v in self.t.items()}}


# College football only: a second rating on what the play deserved, from yards, yards a play, first downs, third downs and penalties. Turnovers are left out as mostly luck.
# Weights fitted on 2015-21; mixing it in at 35% helped margins and totals in every season from 2022 to 2026 (README).
BOX = BASE + "espn_cfb_team_box/team_box_{season}.csv"
BOX_SHARE = .35
BOX_MARGIN = [0.8509, -0.0207, 6.3233, 0.714, 31.2433, -0.0405]      # constant, then home minus away: yards, yards a play, first downs, third-down rate, penalty yards
BOX_TOTAL = [-2.3273, 0.0828, -0.2269, 0.2191, 5.9601, -0.1315]      # constant, then both teams: yards, yards a play, first downs, third-down rate, plays


def deserved(g: pd.DataFrame, box: pd.DataFrame) -> pd.DataFrame:
    """The same games with scores replaced by what the box score says. Games without a full box score keep the real score."""
    b = box.drop_duplicates(["game_id", "team_id"]); n = lambda c: pd.to_numeric(b[c], errors="coerce"); part = lambda c, i, s: pd.to_numeric(b[c].astype(str).str.split(s).str[i], errors="coerce")
    x = pd.DataFrame({"yds": n("totalYards"), "fd": n("firstDowns"), "r3": (part("thirdDownEff", 0, "-") + 2) / (part("thirdDownEff", 1, "-") + 5), "pen": part("totalPenaltiesYards", 1, "-"), "plays": part("completionAttempts", 1, "/") + n("rushingAttempts")})
    x["ypp"] = x["yds"] / x["plays"].where(x["plays"] >= 20); x.index = b["game_id"].astype(int).astype(str) + "_" + b["team_id"].astype(int).astype(str); x = x[~x.index.duplicated()]
    h, a = x.reindex(g["gid"] + "_" + g["h"]), x.reindex(g["gid"] + "_" + g["a"]); f = lambda w, cols, v: w[0] + sum(k * v[c].values for k, c in zip(w[1:], cols))
    H, A = h.reset_index(drop=True), a.reset_index(drop=True); m = f(BOX_MARGIN, ("yds", "ypp", "fd", "r3", "pen"), H - A); t = f(BOX_TOTAL, ("yds", "ypp", "fd", "r3", "plays"), H + A)
    ok = np.isfinite(m) & np.isfinite(t); return g.assign(hs=np.where(ok, (t + m) / 2, g["hs"]), as_=np.where(ok, (t - m) / 2, g["as_"]))


def read_box(season: int, cache_seconds: int = 6 * 3600) -> pd.DataFrame:
    import io
    from data import http
    return pd.read_csv(io.BytesIO(http.get(BOX.format(season=season), as_json=False, cache_seconds=cache_seconds)), low_memory=False)


def add_box(r: "CollegeRating", g: pd.DataFrame, box: pd.DataFrame, before: str, prior: dict | None, start: dict | None = None) -> "CollegeRating":
    """Mix the box-score rating into a football rating. Forecasts are sums of ratings, so mixing ratings mixes forecasts."""
    q = CollegeRating("ncaaf", deserved(g, box) if len(g) else g, before, prior, start); w = BOX_SHARE; mix = lambda a, b, other: {k: (1 - w) * v + w * b.get(k, other) for k, v in a.items()}
    r.m, r.t, r.mu = mix(r.m, q.m, q.m[OTHER]), mix(r.t, q.t, q.t[OTHER]), (1 - w) * r.mu + w * q.mu; return r


def walk(sport: str, games: pd.DataFrame, prior: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """Forecast every game from earlier days only. Returns the games with pm, pt, own (both teams listed) and the final state."""
    out = []
    for season, g in games.groupby("season"):
        for day, k in g.groupby("day"):
            r = CollegeRating(sport, g, day, prior); p = [r.predict(h, a, n) for h, a, n in zip(k["h"], k["a"], k["neutral"])]
            out.append(k.assign(pm=[x[0] for x in p], pt=[x[1] for x in p], own=k["h"].isin(r.m) & k["a"].isin(r.m),
                                n=[min(r.games.get(h, 0), r.games.get(a, 0)) for h, a in zip(k["h"], k["a"])]))
        prior = CollegeRating(sport, g, (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), prior).state()
        prior["season"] = int(season)
    return pd.concat(out), prior


def read(sport: str, season: int, cache_seconds: int = 6 * 3600) -> pd.DataFrame:
    """Schedule file, trimmed to the columns used here."""
    import io
    from data import http
    want = {"status", "status_type_completed", "status_type_name", "game_date", "date", "game_id", "season", "home_team", "away_team", "neutral_site"} | \
           {f"{s}_{c}" for s in ("home", "away") for c in ("id", "score", "abbreviation", "display_name", "short_display_name", "color", "alternate_color")}
    raw = http.get(FILES[sport].format(season=season), as_json=False, cache_seconds=cache_seconds)
    return pd.read_csv(io.BytesIO(raw), usecols=lambda c: c in want, low_memory=False)


def load_state() -> dict:
    return json.loads(STATE.read_text())


def build_state(first: dict[str, int], last: dict[str, int]) -> dict:
    """Run once a year, after a season ends."""
    out = {}
    for sport in FILES:
        prior = None
        for season in range(first[sport], last[sport] + 1):
            g = tidy(sport, read(sport, season)); end = (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            prior = {**CollegeRating(sport, g, end, prior).state(), "season": season}
        out[sport] = prior
        if sport == "ncaaf":
            prior = None
            for season in range(first[sport], last[sport] + 1):
                g = deserved(tidy(sport, read(sport, season)), read_box(season)); end = (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
                prior = {**CollegeRating(sport, g, end, prior).state(), "season": season}
            out["ncaaf_box"] = prior
    return out


if __name__ == "__main__":     # python -m models.college_rating 2025 2026   (last football season, last basketball season)
    import sys
    STATE.write_text(json.dumps(build_state({"ncaaf": 2019, "ncaab": 2021}, {"ncaaf": int(sys.argv[1]), "ncaab": int(sys.argv[2])}), separators=(",", ":")) + "\n")

