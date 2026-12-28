"""Should a quarterback change move the NFL total? Both halves of the live total replayed week by week (plays this season; Elo on last and this season).

Set before looking: change = c x (tonight's starter - the recent starters he replaces, both teams added), c fitted on 2013-20 and judged on 2021-26 at 90% sure
and better in most of those seasons. Compared with no change and with a stand-in for today's rule (half of 4.5 points off one half when last week's starter sits)."""
import numpy as np, pandas as pd
from data import advanced
from models import nfl_rating as R
from models.elo import EloRatingEngine
from models.nfl import NFLEngine
import config
say = lambda *a: print("PROP", *a, flush=True)
W0, W1 = .514191, .485809
G = advanced.nflverse_games(); G = G[(G.season >= 2011) & G.home_score.notna()].sort_values(["season", "week", "gameday", "gametime"]); n = config.norm_nfl
COLS = ["game_id", "week", "season", "posteam", "defteam", "epa", "success", "pass", "rush", "fumble_lost", "passer_player_name", "passer_player_id", "rusher_player_id", "qb_scramble", "qb_kneel", "play_type", "wp"]
num, den = {}, {}; prev = pd.DataFrame(); rows = []
clock = lambda s, w: (s - 2011) * 22 + w
hist = []      # (time, qb, epa, plays)
for y in range(2011, 2027):
    p = advanced.nflverse_pbp(y); p = p[[c for c in COLS if c in p]]; db = R.dropbacks(p); g = G[G.season == y]
    e = NFLEngine(y, pbp_df=p, games_df=g.copy()); elo = EloRatingEngine("nfl")
    for r in G[(G.season == y - 1) & (G.game_type == "REG")].itertuples(): elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=y - 1)
    elo.regress_for_new_season(y); two = G[(G.season == y) | ((G.season == y - 1) & (G.game_type == "REG"))]
    for w in sorted(g.week.unique()):
        now = clock(y, w); num, den = {}, {}
        for t, q, a, b in hist:
            f = .5 ** ((now - t) / R.QB_HALF); num[q] = num.get(q, 0) + a * f; den[q] = den.get(q, 0) + b * f
        lg = sum(num.values()) / max(sum(den.values()), 1); V = lambda q: ((num[q] - lg * den[q] + R.QB_K * R.QB_NEW) / (den[q] + R.QB_K) if q in num else R.QB_NEW) * R.QB_PLAYS
        if y >= 2013 and w >= 4:
            T = e.build_ratings(int(w) - 1); tm = T["teams"]; past = two[clock(two.season, two.week) < now]
            for r in g[g.week == w].itertuples():
                h, a = tm.get(n(r.home_team)) or tm.get(r.home_team), tm.get(n(r.away_team)) or tm.get(r.away_team)
                if not h or not a: continue
                pl = lambda o, d: .5 * (.5 * (o["plays_off"] + d["plays_def"])) + .5 * T["lg_plays"]
                epa = 2 * T["lg_pts"] + (h["off_comp"] + a["def_comp"]) * pl(h, a) * .85 + (a["off_comp"] + h["def_comp"]) * pl(a, h) * .85; el = elo.predict(r.home_team, r.away_team, neutral=r.location == "Neutral")["proj_total"]; s = []; new = []
                for t, q in ((r.home_team, r.home_qb_id), (r.away_team, r.away_qb_id)):
                    k = past[(past.home_team == t) | (past.away_team == t)]; qs = np.where(k.home_team == t, k.home_qb_id, k.away_qb_id)[::-1]; wt = .5 ** (np.arange(len(qs)) / R.ELO_QB_HALF)
                    s.append(V(q) - np.dot(wt, [V(x) for x in qs]) / wt.sum()); new.append(q != qs[0])
                rows.append(dict(season=y, day=r.gameday, y=r.home_score + r.away_score, close=r.total_line, roof=r.roof in ("dome", "closed"), epa=epa, elo=el, s=sum(s), drop=sum(min(x, 0) for x in s), rise=sum(max(x, 0) for x in s), fresh=sum(new), big=min(s)))
        for r in g[g.week == w].itertuples():
            if r.game_type == "REG": elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=y)
        hist += [(clock(y, w), q, a, b) for q, a, b in zip(*[db[db.week == w][c] for c in ("qb", "e", "n")])]
    say("season", y, len(rows))
d = pd.DataFrame(rows).dropna(subset=["s", "y"]); d["now"] = W0 * d.epa + W1 * d.elo; d["left"] = d.y - d.now; old, new = d[d.season < 2021], d[d.season >= 2021]
say("games", len(old), len(new), "rmse now", round(float((new.left ** 2).mean() ** .5), 2), "close", round(float(((new.y - new.close) ** 2).mean() ** .5), 2))
def ols(q, y, cols):
    X = np.c_[np.ones(len(q)), q[cols].values.astype(float)]; A = np.linalg.inv(X.T @ X); b = A @ X.T @ y; e = y - X @ b; se = np.sqrt(np.diag(A) * (e @ e) / (len(q) - X.shape[1])); return b[1:], (b / se)[1:]
for lab, q in (("old", old), ("new", new), ("all", d)):
    for tgt, y in (("our whole total", q.left), ("plays half", q.y - q.epa), ("scores half", q.y - q.elo), ("closing line minus ours", q.close - q.now), ("closing line's own miss", q.y - q.close)):
        k = y.notna(); b, t = ols(q[k], y[k].values, ["s"]); b2, t2 = ols(q[k], y[k].values, ["drop", "rise"]); say(lab, tgt, f"c={b[0]:+.2f} (t {t[0]:+.1f}) | worse QB {b2[0]:+.2f} (t {t2[0]:+.1f}), better QB {b2[1]:+.2f} (t {t2[1]:+.1f})")
def judge(lab, q, move, base):
    a = q.left.values - q.left.mean() if base is None else q.left.values - base; g = a ** 2 - (a - (move - move.mean())) ** 2; u, ix = np.unique(q.day.values, return_inverse=True); Z = np.random.default_rng(1).integers(0, len(u), (4000, len(u))); s, m = np.bincount(ix, g), np.bincount(ix)
    return f"{lab} n={len(q)} gain {100 * g.mean() / np.mean(a ** 2):+.3f}% ({((s[Z].sum(1) / m[Z].sum(1)) > 0).mean():.0%} sure) avg move {np.abs(move).mean():.2f}"
c = ols(old, old.left.values, ["s"])[0][0]; say("fitted c on 2013-20", round(c, 3))
for nm, f in (("fitted", lambda q: c * q.s.values), ("half of it", lambda q: .5 * c * q.s.values), ("today's rule stand-in", lambda q: -W0 * 2.25 * q.fresh.values)):
    say(judge(nm + " unseen 2021-26", new, f(new), None)); say("  real changes only", judge("", new[new.big < -1.5], f(new)[(new.big < -1.5).values], None))
    for y, q in new.groupby("season"): say("  ", y, judge("", q, f(q), None))
b = new[new.big < -1.5]; say("games with a clearly worse QB: ours minus actual", round(float(-b.left.mean()), 2), "| all other games", round(float(-new[new.big >= -1.5].left.mean()), 2), "| closing minus actual", round(float((b.close - b.y).mean()), 2), "n", len(b))
say("average of s", {k: round(float(q.s.mean()), 3) for k, q in (("old", old), ("new", new), ("all", d))}, "average miss", round(float(d.left.mean()), 3)); K = .80
for lab, q in (("new", new), ("all", d)): x = K * (q.s - d.s.mean()); say(lab, "with 0.80 re-centred: average miss", round(float((q.left - x).mean()), 2), "rmse", round(float(((q.left - x) ** 2).mean() ** .5), 3), "was", round(float((q.left ** 2).mean() ** .5), 3), "worse-QB games", round(float((q.left - x)[q.big < -1.5].mean()), 2))
