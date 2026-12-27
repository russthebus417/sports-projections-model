"""Exact settings for the weather in NFL totals and for NBA referees, in the units the live feeds use."""
import json, numpy as np, pandas as pd
from research import wind_check as K
from research.factor_lab import say, H, Ref, E, D
from research.factor_lab2 import ols, boot
from data import advanced
from models.elo import EloRatingEngine
g = advanced.nflverse_games(); g = g[(g.season >= 2003) & g.home_score.notna()].sort_values(["gameday", "gametime"]); elo = EloRatingEngine("nfl"); rows = []; F = {s: json.loads((D / f"wind_{s}.json").read_text()) for s in ("era5", "forecast")}
for r in g.itertuples():
    neu = r.location == "Neutral"; p = elo.predict(r.home_team, r.away_team, neutral=neu)["proj_total"]; out = r.roof in ("outdoors", "open"); rows.append(dict(id=r.game_id, season=r.season, day=r.gameday, left=r.home_score + r.away_score - p, y=r.home_score + r.away_score, line=r.total_line, out=out, neu=neu)); elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=neu, season=r.season)
d = pd.DataFrame(rows); d = d[(d.season >= 2006) & ~d.neu]
def put(q, src): x = q.id.map(F[src]); q = q[x.notna() | ~q.out].copy(); x = q.id.map(F[src]); q["w"] = [v[0] or 0 if isinstance(v, list) else 0 for v in x]; q["t"] = [v[3] if isinstance(v, list) and v[3] is not None else 65 for v in x]; q["r"] = [min(v[4] or 0, .5) if isinstance(v, list) else 0 for v in x]; return q
e = put(d, "era5"); old, new = e[e.season < 2020], e[e.season >= 2020]; f = put(d[d.season >= 2021], "forecast")
for w0 in (6, 8, 10):
    for nm in ("rain", "no rain"):
        X = lambda q: np.c_[(q.w - w0).clip(lower=0), q.r] if nm == "rain" else np.c_[(q.w - w0).clip(lower=0)]; b, t = ols(X(old), old.left.values); mid = float((X(old) @ b[1:]).mean()); level = old.left.mean()
        for lab, q in (("new era5", new), ("forecast 2021+", f)):
            a = (q.left - level).values; delta = X(q) @ b[1:] - mid; v = a ** 2 - (a - delta) ** 2; lo, hi = boot(v, q.day.values); c, tc = ols((X(q) @ b[1:])[:, None], q.left.values); say(f"from {w0} mph {nm}: coef {np.round(b[1:], 3)} t {np.round(t[1:], 1)} center {-mid:+.2f} | {lab} gain over no weather {v.mean():+.2f} ({lo:+.2f} to {hi:+.2f}) right size {c[1]:.2f} t={tc[1]:.1f} biggest {delta.min():.1f}")
R = json.loads((D / "nba_refs.json").read_text()); C = json.loads((D / "nba_close.json").read_text()); n = H.load_multiseason_nba(); say("nba free throws a game", n.assign(f=n.fta_home + n.fta_away).groupby("season_end").f.mean().round(1).to_dict())
crew = pd.Series([len(v) for v in R.values()]).value_counts().to_dict(); say("crew sizes", crew)
