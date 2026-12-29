"""Do we lean to underdogs and unders because of a mistake, or just because we know less than the books?
1. Turning a spread into a win chance: with the closing spread itself, does our formula give the right win rate, and the one the moneyline gives?
2. Is our margin squeezed towards zero (slope of the real margin on ours above 1)?
3. Picks: how underdog sides and favorite sides did against the closing spread and moneyline.
4. NBA and NHL props: our over chance against how often overs really won, by stat, and picks by side."""
import traceback, math, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
phi = lambda x: .5 * (1 + np.vectorize(math.erf)(np.asarray(x, float) / math.sqrt(2))); ex = lambda x: 1 / (1 + np.exp(-x))
def fitsd(m, w):
    best = min(np.arange(4, 25, .1), key=lambda s: -np.mean(w * np.log(np.clip(phi(m / s), 1e-4, 1)) + (1 - w) * np.log(np.clip(1 - phi(m / s), 1e-4, 1)))); return round(float(best), 1)
def games():
    from models.distributions import game_pmfs
    import college as U
    from research.college_study import nm
    from models import college_rating as C
    T = {}
    for s in ("nba", "nfl"):
        d = pd.read_csv(D / f"pastlines_{s}_margin_om.csv"); t = pd.read_csv(D / f"pastlines_{s}_total_ot.csv").drop_duplicates(["date", "h", "a"]); d = d.merge(t[["date", "h", "a", "ot", "ct"]], on=["date", "h", "a"], how="left"); d["f"] = [float(game_pmfs(s, m, tt if tt == tt else (228 if s == "nba" else 45))["ml_home"]) for m, tt in zip(d.cm.fillna(0), d.ct)]; d["fo"] = [float(game_pmfs(s, m, tt if tt == tt else (228 if s == "nba" else 45))["ml_home"]) for m, tt in zip(d.om, d.ct)]; T[s] = d
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str}, low_memory=False, usecols=["gid", "live", "live_t", "own"]); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)]); g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], how="left", suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid").merge(w, on="gid"); j = j[j.own.astype(str).eq("True")]
    sd = U.SPORTS["ncaab"]["sd"][0]; T["ncaab"] = pd.DataFrame(dict(date=j.day, om=j.live, cm=-j.cs, ym=j.hs - j.as_, f=phi(-j.cs.fillna(0) / sd), fo=phi(j.live / sd)))
    for s, d in T.items():
        q = d.dropna(subset=["cm", "om", "ym"]); q = q[q.ym != 0]; w = (q.ym > 0).values * 1.; say(s, "games", len(q), "sd that fits winners from the closing spread", fitsd(q.cm.values, w), "from ours", fitsd(q.om.values, w), "college sd in use", sd if s == "ncaab" else "")
        for lo, hi in ((0, 3), (3, 6), (6, 10), (10, 15), (15, 60)):
            k = (q.cm.abs() > lo) & (q.cm.abs() <= hi); z = q[k]; fav = np.where(z.cm > 0, 1, 0); r = np.where(fav == 1, z.ym > 0, z.ym < 0)
            if len(z) > 40: say(s, f"favorite by {lo}-{hi}", len(z), "won", round(float(r.mean()), 3), "our formula says", round(float(np.where(fav == 1, z.f, 1 - z.f).mean()), 3), "our margin for him", round(float(np.where(fav == 1, z.om, -z.om).mean()), 1), "line", round(float(z.cm.abs().mean()), 1), "real", round(float(np.where(fav == 1, z.ym, -z.ym).mean()), 1))
        b = np.polyfit(q.om, q.ym, 1); b2 = np.polyfit(q.cm, q.ym, 1); hf = len(q) // 2; say(s, "slope of result on ours", round(float(b[0]), 3), "halves", [round(float(np.polyfit(z.om, z.ym, 1)[0]), 3) for z in (q.iloc[:hf], q.iloc[hf:])], "on the line", round(float(b2[0]), 3))
        gap = q.om - q.cm; dog = gap * np.sign(q.cm) < 0; c = q.ym - q.cm; win = np.sign(gap) * c
        for nme, k in (("underdog", dog), ("favorite", ~dog)):
            for mn in (0, 3):
                z = win[k & (gap.abs() >= mn) & (c != 0)]; say(s, "spread picks", nme, "gap", mn, len(z), "won", round(float((z > 0).mean()), 3), "share of picks", round(float((k & (gap.abs() >= mn)).sum() / max((gap.abs() >= mn).sum(), 1)), 2))
    d = pd.read_csv(D / "pastlines_nhl_win_o50.csv").dropna(); say("nhl", len(d), "our spread of chances vs books", round(float(d.o50.std() / d.cw.std()), 2)); m = pd.read_csv(D / "pastlines_mlb_win_o50.csv").dropna()
    for s, d in (("nhl", d), ("mlb", m)):
        X = np.c_[np.ones(len(d)), d.o50]; b = np.zeros(2)
        for _ in range(30): p = ex(X @ b); b += np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X, X.T @ (d.yw - p))
        fav = d.cw > 0; say(s, "favorite won", round(float(np.where(fav, d.yw, 1 - d.yw).mean()), 3), "ours", round(float(np.where(fav, ex(d.o50), 1 - ex(d.o50)).mean()), 3), "books", round(float(np.where(fav, ex(d.cw), 1 - ex(d.cw)).mean()), 3), "slope of result on our log odds", round(float(b[1]), 3), "underdog side", round(float(((d.o50 - d.cw) * np.sign(d.cw) < 0).mean()), 3))
if __name__ == "__main__":
    try: games()
    except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
