"""Exploratory walk-forward replay of existing xG regularization, not a live model change.

Run from model/: OPENBLAS_NUM_THREADS=1 python -m research.soccer_discrepancy_audit
Optionally supply the published model-data soccer_xg.json with --updates.
This compares variants on 2026/27 games already used for exploration; new
untouched matches are needed before any variant is promoted.
"""
from argparse import ArgumentParser
from collections import defaultdict
from datetime import date
from pathlib import Path
import numpy as np
from soccer import score_matrix
from soccer_xg import fit, load

VARIANTS = [("baseline", 365, .7, 4.), ("faster_180", 180, .7, 4.),
            ("faster_90", 90, .7, 4.), ("less_shrink", 365, .7, 2.),
            ("goals_50", 365, .5, 4.)]
LEAGUES = ("EPL", "La Liga", "Serie A", "Bundesliga", "Ligue 1")

def probabilities(lh, la):
    g = np.asarray(score_matrix(float(lh), float(la)))
    return np.array([np.tril(g,-1).sum(), np.trace(g), np.triu(g,1).sum()])

def replay(store, since=date(2026,7,1), until=date(2026,12,27)):
    out = []
    cutoff = since.toordinal()
    for code in LEAGUES:
        rows = sorted(r for r in store["leagues"][code]["matches"].values()
                      if r[0] <= until.isoformat())
        ix = {t:i for i,t in enumerate(sorted({r[1] for r in rows}|{r[2] for r in rows}))}
        n = len(ix)
        days = np.array([date.fromisoformat(r[0]).toordinal() for r in rows])
        h = np.array([ix[r[1]] for r in rows]); a = np.array([ix[r[2]] for r in rows])
        gh,ga = np.array([[r[3],r[4]] for r in rows]).T
        xh,xa = np.array([[r[5] if r[5] is not None else r[3],
                           r[6] if r[6] is not None else r[4]] for r in rows]).T
        history = np.bincount(np.r_[h[days<cutoff],a[days<cutoff]],minlength=n)
        for day in np.unique(days[days>=cutoff]):
            past = days<day
            games = np.bincount(np.r_[h[past],a[past]],minlength=n)
            ids = np.flatnonzero((days==day)&(games[h]>=5)&(games[a]>=5))
            if not len(ids): continue
            all_p = []
            for _,half,mix,ridge in VARIANTS:
                f = fit(h[past],a[past],(mix*xh+(1-mix)*gh)[past],
                        (mix*xa+(1-mix)*ga)[past],.5**((day-days[past])/half),n,ridge)
                lh,la = f(h[ids],a[ids])
                all_p.append([probabilities(x,y) for x,y in zip(np.clip(lh,.3,4),np.clip(la,.25,4))])
            for j,k in enumerate(ids):
                y = np.eye(3)[0 if gh[k]>ga[k] else 2 if gh[k]<ga[k] else 1]
                out.append((day, bool(history[h[k]]==0 or history[a[k]]==0),
                            np.stack([p[j] for p in all_p]), y))
    return out

def summarize(rows):
    if not rows: return
    y = np.stack([r[3] for r in rows])
    p = np.stack([r[2] for r in rows])
    losses = ((p-y[:,None,:])**2).sum(axis=2)
    for k,(name,*_) in enumerate(VARIANTS):
        gain=losses[:,0]-losses[:,k]; by_day=defaultdict(list)
        for r,v in zip(rows,gain): by_day[r[0]].append(v)
        d=np.array([[sum(v),len(v)] for v in by_day.values()])
        b=d[np.random.default_rng(9).integers(0,len(d),(2000,len(d)))].sum(axis=1)
        print(name, "Brier sum", round(float(losses[:,k].mean()),5),
              "90% paired improvement", np.round(np.quantile(b[:,0]/b[:,1],[.05,.95]),5).tolist())

if __name__=="__main__":
    parser=ArgumentParser(); parser.add_argument("--updates",type=Path); args=parser.parse_args()
    rows=replay(load(args.updates))
    for name,subset in [("all",rows),("new top-flight entrants",[r for r in rows if r[1]]),
                        ("returning teams",[r for r in rows if not r[1]])]:
        print(name,"N=",len(subset)); summarize(subset)
