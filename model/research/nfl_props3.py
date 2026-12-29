"""The chosen NFL prop changes together: catch and yards-per-target rates by position (receptions and receiving yards only, learned from more seasons) and half of what past prop lines say. Then the numbers the site uses, and this season's starting record."""
import json, math, traceback
import numpy as np, pandas as pd
from models import skill_props as K
from models.nba_props import prob_over
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research import skill_props_study as T
from research.edge_study import ll
import research.nfl_props2 as N
from models.nba_lineup import norm_name
def run(q, tb, al, sh, yds):
    st, out, own = {}, np.zeros(len(q)), np.zeros(len(q))
    for wk, ii in q.groupby(["season", "week"], sort=True).indices.items():
        for i in ii:
            r = q.iloc[i]; a = st.get((wk[0], r.pid), (0., 0.)); own[i] = K.middle(tb, r.mu) if tb else r.mu; m = r.mu * math.exp(sh * a[0] / (a[1] + 1)); out[i] = m
        for i in ii:
            r = q.iloc[i]
            if r.line == r.line: a = st.get((wk[0], r.pid), (0., 0.)); g = math.log((r.line + .5) / (own[i] + .5)) if tb else math.log((r.line + (r.p - .5) * 1.2 + .3) / (own[i] + .3)); st[(wk[0], r.pid)] = (a[0] * .8 + max(-.7, min(.7, g)), a[1] * .8 + 1)
    return out, st
def main():
    d = N.features().reset_index(drop=True); P = pd.read_csv(D / "props_nfl.csv.gz"); P = P[~((P.season == 2026) & (P.week >= 16))]; de = lambda a: 1 + (a / 100 if a > 0 else 100 / -a); P["o"], P["u"] = P.over.map(de), P.under.map(de); t = 1 / P.o + 1 / P.u; P = P[t.between(1, 1.15)]; P["p"] = 1 / P.o / (1 / P.o + 1 / P.u); P["name"] = P.player.map(norm_name); P["z"] = (P.p - .5).abs(); P = P.sort_values("z").drop_duplicates(["season", "week", "name", "stat", "book"])
    d = d.merge(P.groupby(["season", "week", "name", "stat"]).agg(line=("line", "median"), p=("p", "median")).reset_index(), on=["season", "week", "name", "stat"], how="left").sort_values(["season", "week"], kind="stable").reset_index(drop=True); live = json.loads(open("models/skill_props_params.json").read())["nfl"]; ship, seed = {}, {}
    for s in ("pass_yds", "rush_yds", "rec", "rec_yds"):
        z = d[d.stat == s].copy(); yds = s.endswith("yds"); cat = s.startswith("rec"); F = N.swap(N.B) if cat else N.B
        def fit(tr, F):
            b = T.fit(z[tr], F); mt = np.exp(z.loc[tr, F].values @ b); y = z.y[tr].values; return b, T.table(mt, y) if yds else None, None if yds else round(max(float(((y - mt) ** 2 - mt).sum() / (mt ** 2).sum()), .01), 4)
        old = fit(z.season == 2024, N.B); new = fit(z.season <= 2024, F) if cat else old; res = {}
        for nm, (b, tb, al), FF, sh in (("before", old, N.B, 0.), ("new fit", new, F, 0.), ("new fit + past lines", new, F, .5)):
            z["mu"] = np.exp(np.clip(z[FF].values @ b, -6, 7)); m, _ = run(z, tb, al, sh, yds); q = z.assign(m=m)[(z.line.notna()) & (z.season >= 2025)]; md = np.array([K.middle(tb, x) for x in q.m]) if tb else q.m.values; po = np.clip([K.over_from_table(tb, x, l) if tb else prob_over(x, al, l) for x, l in zip(q.m, q.line)], .02, .98); w = (q.y > q.line).values; k = (q.y != q.line).values
            res[nm] = (np.abs(q.y - md), ll(po, w)[k]); g = res["before"][0] - res[nm][0]; lo, hi = boot(np.asarray(g), q.date.values); say("FINAL", s, nm, "n", len(q), "avg miss", round(float(res[nm][0].mean()), 3), "books", round(float((q.y - q.line).abs().mean()), 3), "over/under error", round(float(res[nm][1].mean()), 4), "books", round(float(ll(q.p.values, w)[k].mean()), 4), f"gain {float(g.mean()):+.3f} ({lo:+.3f} to {hi:+.3f})", pd.Series(np.asarray(g)).groupby(q.season.values).mean().round(3).to_dict())
        if cat: b, tb, al = fit(z.season <= 2025, F); ship[s] = {"coef": [round(float(v), 4) for v in b], **({"table": tb} if tb else {"alpha": al})}; z["mu"] = np.exp(z[F].values @ b)
        else: tb = live[s].get("table"); al = live[s].get("alpha"); z["mu"] = np.exp(z[N.B].values @ np.array(live[s]["coef"]))
        z = z[z.season == 2026]; _, st = run(z, tb, al, .5, yds); nm = dict(zip(z.pid, z.name))
        for (y, pid), a in st.items(): seed.setdefault(nm[pid], {})[s] = [round(a[0], 3), round(a[1], 3)]
    for tag, x in (("SHIP", ship), ("MEN", seed)):
        j = json.dumps(x, separators=(",", ":"))
        for i in range(0, len(j), 3000): say(tag, f"{i // 3000:04d}|" + j[i:i + 3000] + "|")
if __name__ == "__main__":
    try: main()
    except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
