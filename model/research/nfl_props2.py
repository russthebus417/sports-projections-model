"""Better NFL player projections. Decided before looking: every version is fitted on 2017-24, judged on 2025 and 2026 (weeks 1-15) apart; past prop lines use a fixed half share.
Bar: smaller miss in both judged seasons and in 95% of reshuffles together. Also shown: how it compares with the books' own lines on the same players."""
import math, traceback, json
import numpy as np, pandas as pd
from models import skill_props as K
from models.nba_props import prob_over
from models.nba_lineup import norm_name
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research import skill_props_study as T
from research.edge_study import expit, logit, ll
import config
RATE = {"RB": {"rec": .77, "rec_yds": 5.8, "rush_yds": 4.3}, "FB": {"rec": .77, "rec_yds": 5.8, "rush_yds": 4.0}, "TE": {"rec": .71, "rec_yds": 7.6}, "WR": {"rec": .63, "rec_yds": 8.2, "rush_yds": 5.5}, "QB": {"rush_yds": 4.9}}
grp = lambda p: "RB" if p in ("RB", "FB") else p
def features():
    ys = range(2016, 2027); st = pd.concat([T.csv(T.NV + f"stats_player/stats_player_week_{y}.csv") for y in ys]); sn = pd.concat([T.csv(T.NV + f"snap_counts/snap_counts_{y}.csv") for y in ys]); inj = pd.concat([T.csv(T.NV + f"injuries/injuries_{y}.csv") for y in ys]); g = T.csv(T.NV + "schedules/games.csv"); g = g[g.season >= 2016]
    bad = lambda d: (d.season == 2026) & (d.week >= 16); st, sn, inj, g = (d[~bad(d)] for d in (st, sn, inj, g)); I = {}
    for s, w, p, r in zip(inj.season, inj.week, inj.gsis_id, inj.report_status):
        if r in T.MISS: I.setdefault((s, w), {})[p] = T.MISS[r]
    G = {}
    for r in g.itertuples():
        a, h = config.norm_nfl(r.away_team), config.norm_nfl(r.home_team); w = max(0., (r.wind if r.wind == r.wind else 0.) - 8) / 10 if r.roof in ("outdoors", "open") else 0.
        G[(r.season, r.week, h)] = (r.gameday, -r.spread_line, r.total_line, True, w); G[(r.season, r.week, a)] = (r.gameday, r.spread_line, r.total_line, False, w)
    S = K.NflState(); PA = {p: K.Allowed(6., .3) for p in ("RB", "WR", "TE", "QB")}; TE = {}; rows = []
    for season, week, games in K.nfl_weeks(st, sn):
        if season >= 2017:
            for team, (opp, pl) in games.items():
                if (season, week, team) not in G: continue
                day, sp, tot, home, wind = G[(season, week, team)]; ok = sp == sp and tot == tot; miss = I.get((season, week), {})
                f = S.project(team, opp, list(pl), miss, tot if ok else None, sp if ok else None, home); now = S.week_no.get(team, 0)
                qb = max(((t.slow["att"] / t.ns * (1 - miss.get(q, 0.)) * (1. if t.last == now else .3), q) for q, t in S.p.items() if t.team == team and t.pos == "QB" and t.ns and now - t.last <= 4), default=(0, None))[1]; te = TE.get(team, {"y": 0., "a": 0.})
                E = lambda y, a: (y + 200 * 7.) / (a + 200); qe = math.log(E(S.p[qb].slow["pass_yds"], S.p[qb].slow["att"]) / E(te["y"], te["a"])) if qb else 0.
                for pid, x in f.items():
                    t = S.p[pid]; pos = grp(pl[pid][1])
                    for s, v in x.items():
                        vol = K.NFL_STATS[s]; r0 = RATE.get(pos, {}).get(s, K.NFL_RATE[s]); eff = math.log((t.slow[s] + K.NFL_PRIOR[s] * r0) / (t.slow[vol] + K.NFL_PRIOR[s])); po = PA[pos].ratio(opp, s) if pos in PA else 1.
                        rows.append((season, week, day, team, pid, norm_name(pl[pid][0]), s, pos, pl[pid][2][s], *v, eff, math.log(max(po, .3)), qe, wind, float(pos == "RB"), float(pos == "TE"), min(t.games, 8) / 8, math.log(t.ns)))
        S.add_week(season, games)
        for team, (opp, pl) in games.items():
            by = {}
            for pid, (n, p, row) in pl.items():
                for k in K.NFL_STATS: by.setdefault(grp(p), dict.fromkeys(K.NFL_STATS, 0.))[k] += row[k]
            for p, tot in by.items():
                if p in PA: PA[p].add(season, opp, tot)
            e = TE.setdefault(team, {"y": 0., "a": 0.}); y, a = sum(r[2]["pass_yds"] for r in pl.values()), sum(r[2]["att"] for r in pl.values()); e["y"] = e["y"] * .917 + y; e["a"] = e["a"] * .917 + a
    return pd.DataFrame(rows, columns=["season", "week", "date", "team", "pid", "name", "stat", "pos", "y", *K.NFL_FEATURES, "eff_pos", "opp_pos", "qb_eff", "wind", "is_rb", "is_te", "exp", "logn"])
B = list(K.NFL_FEATURES); swap = lambda c: ["eff_pos" if x == "log_efficiency" else x for x in c]
V = {"live setup": B, "position rates": swap(B), "+position in opponent": swap(B) + ["opp_pos"], "+quarterback": swap(B) + ["opp_pos", "qb_eff"], "+wind": swap(B) + ["opp_pos", "qb_eff", "wind"], "+position": swap(B) + ["opp_pos", "qb_eff", "wind", "is_rb", "is_te"]}
def main():
    d = features().reset_index(drop=True); say("rows", len(d), d.groupby("season").size().to_dict()); med = {}
    for s in K.NFL_STATS:
        for n, F in {"live fit (2024-25 only)": B, **V}.items():
            tr = (d.stat == s) & ((d.season == 2024) if n.startswith("live fit") else (d.season <= 2024)); m = d.stat == s
            if s.startswith("pass"): F = [x for x in F if x not in ("is_rb", "is_te")]
            if s == "rush_yds": F = [x for x in F if x not in ("qb_eff",)]
            b = T.fit(d[tr], F); mu = np.exp(np.clip(d.loc[m, F].values @ b, -6, 7)); mt = np.exp(d.loc[tr, F].values @ b); tb = T.table(mt, d.y[tr].values) if s.endswith("yds") else None
            d.loc[m, "mu|" + n] = mu; d.loc[m, "md|" + n] = [K.middle(tb, x) for x in mu] if tb else mu; med[(s, n)] = (tb, None if tb else round(max(float(((d.y[tr].values - mt) ** 2 - mt).sum() / (mt ** 2).sum()), .01), 4), [round(float(v), 3) for v in b])
        q = d[(d.stat == s) & (d.season >= 2025)]
        for n in ["live fit (2024-25 only)", *V]:
            g = (q.y - q["mu|live setup"]) ** 2 - (q.y - q["mu|" + n]) ** 2; lo, hi = boot(g.values, q.date.values); r = lambda z, c: round(float(np.sqrt(((z.y - z[c]) ** 2).mean())), 3); say(s, n, "rmse 2025", r(q[q.season == 2025], "mu|" + n), "2026", r(q[q.season == 2026], "mu|" + n), "avg miss", round(float((q.y - q["md|" + n]).abs().mean()), 3), f"gain {g.mean():+.4f} ({lo:+.4f} to {hi:+.4f})", med[(s, n)][2] if n == "+position" else "")
    P = pd.read_csv(D / "props_nfl.csv.gz"); say("props", len(P), list(P.columns), P.groupby("season").week.agg(["min", "max", "size"]).to_dict("index")); P = P[~((P.season == 2026) & (P.week >= 16))]
    dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a); P["o"], P["u"] = P.over.map(dec), P.under.map(dec); t = 1 / P.o + 1 / P.u; P = P[t.between(1, 1.15)]; P["p"] = 1 / P.o / (1 / P.o + 1 / P.u); P["name"] = P.player.map(norm_name); P["z"] = (P.p - .5).abs(); P = P.sort_values("z").drop_duplicates(["season", "week", "name", "stat", "book"])
    L = P.groupby(["season", "week", "name", "stat"]).agg(line=("line", "median"), p=("p", "median")).reset_index(); d = d.merge(L, on=["season", "week", "name", "stat"], how="left"); d = d.sort_values(["season", "week"], kind="stable").reset_index(drop=True); d.drop(columns=[c for c in d if c.startswith("mu|") and c not in ("mu|live setup", "mu|+position", "mu|live fit (2024-25 only)")]).to_csv(D / "nfl_props2.csv.gz", index=False)
    for s in K.NFL_STATS:
        for n in ("live fit (2024-25 only)", "+position"):
            q = d[(d.stat == s)].copy(); tb, al, _ = med[(s, n)]; q["r"] = 0.; st = {}; res = np.zeros(len(q))
            for wk, z in q.groupby(["season", "week"], sort=True):
                for i, pid in zip(z.index, z.pid): a = st.get((wk[0], pid)); res[q.index.get_loc(i)] = a[0] / (a[1] + 1.) if a else 0.
                for r in z.itertuples():
                    if r.line == r.line:
                        c = d.at[r.Index, "md|" + n]; gap = math.log((r.line + .5) / (c + .5)) if s.endswith("yds") else math.log((r.line + (r.p - .5) * 1.2 + .3) / (c + .3)); a = st.get((wk[0], r.pid), (0., 0.)); st[(wk[0], r.pid)] = (a[0] * .8 + np.clip(gap, -.7, .7), a[1] * .8 + 1)
            q["r"] = res; q = q[q.line.notna()]
            for sh in (0., .5, .7, 1.):
                mu = q["mu|" + n] * np.exp(sh * q.r); md = np.array([K.middle(tb, x) for x in mu]) if tb else mu.values; po = np.array([K.over_from_table(tb, x, l) if tb else prob_over(x, al, l) for x, l in zip(mu, q.line)]); w = (q.y > q.line).values; k = (q.y != q.line).values; a = np.abs(q.y - md)
                if sh == 0: a0, l0 = a, ll(np.clip(po, .02, .98), w)
                l1 = ll(np.clip(po, .02, .98), w); g = (l0 - l1)[k] if (l0 - l1).mean() == (l0 - l1).mean() else 0; lo, hi = boot((a0 - a).values, q.date.values); say("LINES", s, n, "share", sh, "n", len(q), "avg miss", round(float(a.mean()), 3), "books", round(float((q.y - q.line).abs().mean()), 3), "| over/under error", round(float(l1[k].mean()), 4), "books", round(float(ll(q.p.values, w)[k].mean()), 4), f"| miss gain {float((a0 - a).mean()):+.3f} ({lo:+.3f} to {hi:+.3f})", (a0 - a).groupby(q.season).mean().round(3).to_dict())
if __name__ == "__main__":
  try: main()
  except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
