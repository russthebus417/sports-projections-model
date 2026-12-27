"""Pre-registered live validation of the 15% raw-model challenger; no live weights are written."""
from __future__ import annotations
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import numpy as np
from forecast_tracker import blend, finite, iso, probability

# Fixed BEFORE confirmation observations. Earlier records are descriptive only.
CONFIRM_FROM = datetime(2026, 12, 28, tzinfo=timezone.utc)
WEIGHT = .15
MIN_GAMES = 200
MIN_DAYS = 30
SPORTS = ("nfl", "nba", "nhl", "mlb", "ncaaf", "ncaab", "soccer", "ufc")
METRICS = ("margin", "total", "win")

def paired_rows(ledger):
    groups = defaultdict(list)
    for r in ledger.get("games", {}).values():
        sport, start, res = r.get("sport"), iso(r.get("start_utc")), r.get("result") or {}
        h, a = res.get("home"), res.get("away")
        if not start or not all(finite(v) and v >= 0 for v in (h,a)):
            continue
        for metric, v in (r.get("metrics") or {}).items():
            if metric not in METRICS: continue
            # The binary home-win ledger cannot validate a complete soccer 1X2 model.
            if sport == "soccer" and metric == "win": continue
            cap, rec = iso(v.get("captured_at")), iso(v.get("recorded_at"))
            if not cap or not rec or not cap <= rec < start: continue
            raw, market = v.get("model"), v.get("market")
            if not all((probability if metric == "win" else finite)(x) for x in (raw, market)): continue
            if metric == "margin": y = None if sport == "ufc" else h-a
            elif metric == "total": y = res.get("total_rounds") if sport == "ufc" else h+a
            else: y = float(h>a) if h!=a else None
            if not finite(y): continue
            candidate = blend(raw, market, WEIGHT, metric=="win")
            if metric == "win":
                # Brier points, comparable with forecast_tracker.
                loss = lambda x: 100*(x-y)**2
            else: loss = lambda x: abs(x-y)
            groups[sport, metric].append((start.date().isoformat(), v.get("model_version") or "unrecorded",
                                           cap >= CONFIRM_FROM, loss(market), loss(raw), loss(candidate)))
    return groups

def summarize(rows):
    n = len(rows); days = len({r[0] for r in rows})
    if not n: return {"n":0,"days":0}
    x = np.array([r[3:] for r in rows]); scores = x.mean(axis=0)
    out = {"n":n,"days":days,"market":float(scores[0]),"model":float(scores[1]),
           "challenger":float(scores[2]),"gain":float(scores[0]-scores[2])}
    if days >= MIN_DAYS:
        _, ix = np.unique([r[0] for r in rows], return_inverse=True)
        sums = np.bincount(ix, weights=x[:,0]-x[:,2]); counts = np.bincount(ix)
        rng = np.random.default_rng(20261227)
        w = rng.integers(0, days, (5000, days))
        dist = sums[w].sum(1)/counts[w].sum(1)
        out["gain_ci95"] = [float(v) for v in np.quantile(dist, [.025,.975])]
    return out

def review(ledger):
    groups = paired_rows(ledger); out = {}
    for sport in SPORTS + tuple(sorted({s for s,m in groups if s not in SPORTS})):
        out[sport] = {}
        for metric in METRICS:
            if (sport,metric) in (("soccer","win"),("ufc","margin")): continue
            rows = groups[sport,metric]
            # Never pool different model versions for promotion. Unversioned records are descriptive.
            versions = {}
            for v in sorted({r[1] for r in rows if r[2] and r[1] != "unrecorded"}):
                s = summarize([r for r in rows if r[2] and r[1]==v])
                if s["n"] < MIN_GAMES or s["days"] < MIN_DAYS: status = "insufficient sample"
                elif s["gain_ci95"][0] > 0: status = "manual review candidate"
                elif s["gain_ci95"][1] < 0: status = "challenger worse"
                else: status = "inconclusive"
                versions[v] = {**s,"status":status}
            out[sport][metric] = {"all":summarize(rows),"confirmation_by_version":versions}
    return {"weight":WEIGHT,"confirm_from":CONFIRM_FROM.isoformat(),"minimum_games":MIN_GAMES,
            "minimum_days":MIN_DAYS,"sports":out,"note":"Descriptive paired first-pregame scores; UTC day-block intervals; exploratory per-metric intervals, not adjusted for multiple reviews. No automatic promotion."}

def markdown(report):
    lines = ["# Live model vs same-time market","", "Lower error is better (MAE for points; Brier points for win probability).",
             "15% raw-model challenger; all rows below are descriptive, not a promotion decision.","",
             "| Sport | Metric | Games | Market | Raw model | 15% model |","|---|---|---:|---:|---:|---:|"]
    for sport, metrics in report["sports"].items():
        for metric, r in metrics.items():
            a = r["all"]
            vals = [f'{a[k]:.3f}' if k in a else "—" for k in ("market","model","challenger")]
            lines.append(f'| {sport.upper()} | {metric} | {a["n"]} | '+" | ".join(vals)+" |")
    lines += ["","## Confirmation by model version","",
              "Confirmation begins "+report["confirm_from"]+"; at least 200 games and 30 distinct UTC days per version and metric. A positive 95% paired day-block interval is only a candidate for manual review; repeated testing and multiple metrics require independent confirmation."]
    for sport, metrics in report["sports"].items():
        for metric,r in metrics.items():
            for version,s in r["confirmation_by_version"].items():
                lines.append(f'- {sport} {metric} ({version}): {s["status"]}, {s["n"]} games / {s["days"]} days.')
    lines += ["","Soccer win is excluded: binary home-win is not a complete three-way forecast. UFC total requires actual rounds; no UFC margin. No live weight changes."]
    return "\n".join(lines)+"\n"

def main():
    p=argparse.ArgumentParser();p.add_argument("--ledger",required=True);p.add_argument("--out",required=True);p.add_argument("--summary",required=True);a=p.parse_args()
    report=review(json.loads(Path(a.ledger).read_text()))
    Path(a.out).write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    Path(a.summary).write_text(markdown(report))
if __name__=="__main__": main()
