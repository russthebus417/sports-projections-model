"""Do missing defenders matter in college football beyond the quarterback and skill yards we already count? Fitted 2019-23, judged 2024-26.
Defenders = share of recent tackles, tackles for loss, passes defended by regulars who recorded nothing tonight (hindsight, so the most it could be worth)."""
import traceback
import numpy as np, pandas as pd
from college_outs import BOX
from models import college_rating as C
from research.factor_lab import say
from research.factor_lab2 import boot, ols

def main():
    g = pd.concat([C.tidy("ncaaf", pd.read_csv(C.FILES["ncaaf"].format(season=y), low_memory=False)) for y in range(2019, 2027)]); w, _ = C.walk("ncaaf", g); w = w[w.own].copy()
    d = pd.concat([pd.read_csv(BOX.format(season=y), low_memory=False) for y in range(2019, 2027)]); n = lambda c: pd.to_numeric(d[c], errors="coerce").fillna(0) if c in d else 0.
    d["att"] = pd.to_numeric(d["completions/passingAttempts"].astype(str).str.split("/").str[1], errors="coerce").fillna(0); d["sk"] = n("rushingYards").clip(lower=0) + n("receivingYards").clip(lower=0); d["tk"] = n("totalTackles"); d["big"] = n("tacklesForLoss") + n("sacks") + 1.5 * n("passesDefended")
    d = d[d.athlete_id.notna() & d.game_id.notna()]; d["gid"] = d.game_id.astype(int).astype(str); d["t"] = d.team_id.astype(int).astype(str); d["p"] = d.athlete_id.astype(int); b = d.groupby(["gid", "t", "p"], as_index=False)[["att", "sk", "tk", "big"]].sum(); b.loc[b.att >= 5, "sk"] = 0
    box = {k: v.set_index("p") for k, v in b.groupby(["gid", "t"])}; day = dict(zip(g.gid, g.day)); seas = dict(zip(g.gid, g.season)); gt = {}
    for (i, t) in box:
        if i in day: gt.setdefault((seas[i], t), []).append((day[i], i))
    F = {}
    for (y, t), L in gt.items():
        L.sort(); hist = []
        for _, i in L:
            now = box[(i, t)]
            if len(hist) >= 4 and now.att.sum() >= 5 and now.tk.sum() >= 25:
                act = set(now.index[(now.att > 0) | (now.sk > 0) | (now.tk > 0) | (now.big > 0)]); f = {}
                for c in ("att", "sk", "tk", "big"):
                    H = pd.concat([h[c] * .85 ** (len(hist) - 1 - k) for k, h in enumerate(hist)]).groupby(level=0).sum(); tot = H.sum()
                    if c == "att": q = H.idxmax(); f["qb"] = H[q] / tot if q not in set(now.index[now.att > 0]) and H[q] / tot > .4 else 0.
                    else: f[c] = H[[p for p in H.nlargest(12 if c in ("tk", "big") else 6).index if p not in act]].sum() / tot if tot else 0.
                F[(i, t)] = f
            hist.append(now)
    for c in ("qb", "sk", "tk", "big"):
        h = [F.get((i, x), {}).get(c, np.nan) for i, x in zip(w.gid, w.h)]; a = [F.get((i, x), {}).get(c, np.nan) for i, x in zip(w.gid, w.a)]; w[c] = np.array(a) - np.array(h); w["s" + c] = np.array(a) + np.array(h)
    w = w.dropna(subset=["qb", "sk", "tk", "big"]); w["e"] = w.hs - w.as_ - w.pm; w["et"] = w.hs + w.as_ - w.pt; o, v = w[w.season <= 2023], w[w.season >= 2024]; say("games", len(o), len(v), "average share of tackles missing a side", round(float(w.stk.mean() / 2), 3))
    for y, p, base in (("e", "", ["qb", "sk"]), ("et", "s", ["sqb", "ssk"])):
        for add in (["tk"], ["big"], ["tk", "big"]):
            X = base + [p + c for c in add]; b1, t1 = ols(o[X].values, o[y].values)[:2]; b2, t2 = ols(v[X].values, v[y].values)[:2]; say(y, X, "old", np.round(b1[1:] if len(b1) > len(X) else b1, 2), np.round(t1[1:] if len(t1) > len(X) else t1, 1), "new", np.round(b2[1:] if len(b2) > len(X) else b2, 2), np.round(t2[1:] if len(t2) > len(X) else t2, 1))
            A = lambda z, c: np.c_[np.ones(len(z)), z[c].values]; f0 = np.linalg.lstsq(A(o, base), o[y].values, rcond=None)[0]; f1 = np.linalg.lstsq(A(o, X), o[y].values, rcond=None)[0]; r0 = v[y].values - A(v, base) @ f0; r1 = v[y].values - A(v, X) @ f1; gain = r0 ** 2 - r1 ** 2; lo, hi = boot(gain, v.day.values); say("   unseen gain", round(float(gain.mean()), 2), f"90% {lo:+.2f} to {hi:+.2f}", "miss", round(float(np.abs(r0).mean()), 3), round(float(np.abs(r1).mean()), 3))
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
