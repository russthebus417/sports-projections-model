"""Past lines again, against the FULL NHL and MLB models (goalies, expected goals, starting pitchers) and as a plain fixed share in the NFL and NBA.
A fixed share fits nothing to results, so every game counts as a fair test; the line rating's own settings are chosen only by how near it lands to the next closing line on the earlier half."""
import traceback
import numpy as np, pandas as pd
from research.factor_lab import say
from research.factor_lab2 import boot
from research import full_model_study as F, past_lines as P, early_lines as E
from backtest import historical_data as H
lg, sg = P.logit, P.sg
def pick(d, c, sign):
    best = None
    for half in (7, 10, 15, 21, 45):
        for lam in (.1, .2, .5, 1.):
            r = P.ratings(d, c, half, lam, sign, 0); k = np.isfinite(r) & d[c].notna().values; k &= np.arange(len(d)) < len(d) // 2; v = float(((r - d[c].values)[k] ** 2).mean())
            if best is None or v < best[0]: best = (v, half, lam, r)
    return best
def shares(tag, d, o, c, y, sign, win):
    v, half, lam, r = pick(d, c, sign); q = d.assign(r=r).dropna(subset=["r", o, c, y]); L = (lambda f: -(q[y] * np.log(sg(f)) + (1 - q[y]) * np.log(1 - sg(f)))) if win else (lambda f: (q[y] - f) ** 2); base = L(q[o]); m = lambda f: round(float(L(f).mean() if win else np.sqrt(L(f).mean())), 4)
    say(tag, "games", len(q), "half", half, "pull", lam, "ours", m(q[o]), "past lines alone", m(q.r), "close", m(q[c]), "| distance to close: ours", round(float(np.sqrt(((q[o] - q[c]) ** 2).mean())), 3), "past", round(float(np.sqrt(((q.r - q[c]) ** 2).mean())), 3))
    for w in (.15, .25, .35, .5, .65, .8):
        g = base - L((1 - w) * q[o] + w * q.r); lo, hi = boot(g.values, q.date.values); h = q.date.values < q.date.iloc[len(q) // 2]; say(tag, "share", w, "miss", m((1 - w) * q[o] + w * q.r), f"gain {g.mean():+.4f} (90% {lo:+.4f} to {hi:+.4f}) halves {g[h].mean():+.4f} {g[~h].mean():+.4f}", g.groupby(q.date.str[:4]).mean().round(4).to_dict())
    return q
def full(sport):
    real = F.probs
    def probs(s, mh, ma, o): return {**real(s, mh, ma, o), "mm": mh - ma, "mt": mh + ma}
    F.probs = probs; rows = getattr(F, f"{sport}_rows")(); F.probs = real; s = getattr(H, f"load_multiseason_{sport}")(); who = {str(r["game_id"]): (r["home_abbr"], r["away_abbr"], float(r["home_score"]), float(r["away_score"])) for r in s.to_dict("records")}; L = []
    for r in rows:
        h, a, hs, as_ = who[str(r["game_id"])]; nm = "starter+last season" if sport == "nhl" else "pitcher+team last season"; m = r["models"][nm]; e = r["models"]["elo"]["ml"]
        L.append(dict(date=r["date"], h=h, a=a, yw=float(hs > as_), yt=hs + as_, ot=m["mt"], cw=lg(r["pc"]["ml"]) if "ml" in r["pc"] else np.nan, ct=r["odds"].get("total") or np.nan, **{f"o{int(x*100)}": x * lg(np.clip(m["ml"], .02, .98)) + (1 - x) * lg(np.clip(e, .02, .98)) for x in (.5, .65)}))
    d = pd.DataFrame(L).sort_values("date", kind="stable").reset_index(drop=True); shares(sport + " win (full model + elo half)", d, "o50", "cw", "yw", -1, True); shares(sport + " win (65% full)", d, "o65", "cw", "yw", -1, True); shares(sport + " total", d, "ot", "ct", "yt", 1, False)
def fixed(sport):
    from backtest import runner_v25 as R
    got = {}; real = P.ratings
    cap = {}; keep = R._run_challengers_for_sport; R._run_challengers_for_sport = lambda s, rows, **k: cap.__setitem__(s, rows) or {}
    getattr(R, f"run_{sport}_v25")(); R._run_challengers_for_sport = keep; df = getattr(H, f"load_multiseason_{sport}")(); hc, ac = ("abbr_home", "abbr_away") if "abbr_home" in df else ("home_abbr", "away_abbr") if "home_abbr" in df else ("home_team", "away_team"); gid = next(c for c in ("game_id", "GAME_ID", "id", "game_pk") if c in df); who = {str(x[0]): (str(x[1]), str(x[2])) for x in df[[gid, ac, hc]].itertuples(index=False)}
    rows = [r for r in cap[sport] if not (sport == "nfl" and r["date"] >= E.NFL_FORWARD)]; op = E.openers(sport, {r["date"] for r in rows if r["date"] >= "2021-07-01"}) if sport != "nfl" else {}; L = []
    for r in rows:
        a, h = who.get(str(r["game_id"]), ("", "")); c = (op.get((r["date"], a, h)) or (None, None))[1] or r.get("odds") or {}; L.append(dict(date=r["date"], h=h, a=a, ym=r["act_margin"], yt=r["act_total"], om=r["bm"], ot=r["bt"], cm=-c["spread_home"] if c.get("spread_home") is not None else np.nan, ct=c.get("total") or np.nan))
    d = pd.DataFrame(L).sort_values("date", kind="stable").reset_index(drop=True); d = d[d.cm.notna() | d.ct.notna()].reset_index(drop=True)
    shares(sport + " margin", d, "om", "cm", "ym", -1, False); shares(sport + " total", d, "ot", "ct", "yt", 1, False)
if __name__ == "__main__":
    for f, s in ((full, "nhl"), (full, "mlb"), (fixed, "nfl"), (fixed, "nba")):
        try: f(s)
        except Exception: say(s, "ERROR", traceback.format_exc()[-900:].replace("\n", " / "))
