"""Prospective timing study. Research-only forecasts, never play selection.

One latest verified observation per event/metric/window, fixed before kickoff.
Closing proxy is a separate recent market observation, not the actual result.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from statistics import mean
from collections import defaultdict

from forecast_tracker import blend, finite, iso, key, teams, comparison

# Minutes remaining: lower inclusive, upper exclusive. No backfill.
WINDOWS = {"12-36h": (720, 2160), "6-12h": (360, 720),
           "2-6h": (120, 360), "30m-2h": (30, 120), "near_close": (0, 30)}
WEIGHT = .15
MAX_AGE = timedelta(minutes=20)
MIN_GAMES, MIN_DAYS = 200, 30
POINT_SPREAD_SPORTS = {"nba", "nfl", "ncaaf", "ncaab"}


def window(minutes):
    return next((k for k, (lo, hi) in WINDOWS.items() if lo <= minutes < hi), None)


def fresh_consensus(m):
    c = m.get("consensus") or {}
    names = {str(x).strip().lower() for x in c.get("books") or [] if x}
    names -= {"consensus", "market consensus", "fair"}
    valid = set()
    for b in m.get("books") or []:
        name = str(b.get("book") or "").strip().lower()
        if b.get("stale") is not False or name not in names:
            continue
        sides = ("a", "b", "d") if m.get("three_way") else ("a", "b")
        # Soccer uses a distinct draw key in the published quote schema.
        if m.get("three_way") and "d" not in b:
            sides = ("a", "b", "draw")
        if all(finite((b.get(s) or {}).get("price")) and abs(b[s]["price"]) >= 100 for s in sides):
            valid.add(name)
    return len(names) >= 2 and names == valid and finite(c.get("n_books")) and c["n_books"] >= 2


def observe(g, now):
    start, captured = iso(g.get("start_utc")), iso(g.get("snapshot_captured_at"))
    status = str(g.get("status") or "").upper()
    if (not start or not captured or not captured <= now < start or now-captured > MAX_AGE
            or g.get("result") or g.get("carried_snapshot") or not all(teams(g))
            or not g.get("model_version")
            or g.get("data_quality_badge") not in ("good", "partial")
            or any(w in status for w in ("FINAL", "IN_PROGRESS", "IN PROGRESS", "CANCEL", "POSTPON", "SUSPEND", "LIVE"))):
        return None
    bucket = window((start-now).total_seconds()/60)
    # Both model capture and publication time must belong to the same window.
    if not bucket or bucket != window((start-captured).total_seconds()/60):
        return None
    c = comparison(g)
    markets = {m["market"]: m for m in g.get("markets") or [] if "market" in m}
    vals = {}
    for metric, market in (("margin", "spread"), ("total", "total"), ("win", "moneyline")):
        if metric == "margin" and g["sport"] not in POINT_SPREAD_SPORTS:
            continue  # puck/run/Asian handicap isn't a neutral expected margin
        m = markets.get(market) or {}
        if not fresh_consensus(m):
            continue
        v = c[metric]
        if not all(finite(v.get(x)) for x in ("model", "market")):
            continue
        vals[metric] = {"model": v["model"], "market": v["market"],
                        "model_version": g["model_version"], "captured_at": captured.isoformat(),
                        "observed_at": now.isoformat(), "three_way": bool(m.get("three_way"))}
    return (bucket, vals) if vals else None


def update(dashboard, ledger, now):
    if ledger.get("version", 1) != 1 or not isinstance(ledger.get("games", {}), dict):
        raise ValueError("Unsupported timing ledger")
    records = ledger.setdefault("games", {})
    ledger["version"] = 1
    for g in dashboard.get("slate") or []:
        k = key(g)
        if not k:
            continue
        observation = observe(g, now)
        if not observation:
            continue
        r = records.setdefault(k, {"sport": g["sport"], "teams": list(teams(g)),
                                   "start_utc": g["start_utc"], "windows": {}})
        if tuple(r["teams"]) != teams(g) or iso(r["start_utc"]) != iso(g["start_utc"]) or r.get("result"):
            continue  # never merge rescheduled games or flipped teams
        bucket, values = observation
        for metric, v in values.items():
            stored = r["windows"].setdefault(bucket, {})
            old = stored.get(metric)
            if not old or iso(v["captured_at"]) > iso(old["captured_at"]):
                stored[metric] = v
    for g in (dashboard.get("slate") or []) + (dashboard.get("recent") or []):
        r = records.get(key(g))
        if not r or tuple(r["teams"]) != teams(g) or iso(r["start_utc"]) != iso(g.get("start_utc")):
            continue
        status = str(g.get("status") or "").upper()
        if status and "FINAL" not in status and status not in ("COMPLETED", "FT"):
            continue
        actual = g.get("result") or {}
        h, a = actual.get("home_score"), actual.get("away_score")
        if now >= iso(r["start_utc"]) and all(finite(x) and x >= 0 for x in (h, a)):
            r["result"] = {"home": h, "away": a}
            if finite(actual.get("total_rounds")) and actual["total_rounds"] >= 0:
                r["result"]["total_rounds"] = actual["total_rounds"]
    ledger["updated_at"] = now.isoformat()
    ledger["summary"] = summarize(records)
    return ledger


def outcome(r, metric, v):
    actual = r.get("result")
    if not actual:
        return None
    h, a = actual["home"], actual["away"]
    if metric == "win":
        # Soccer draw = no home win, not an away win. Other ties are void here.
        return float(h > a) if h != a or v["three_way"] else None
    if metric == "margin":
        return h-a
    return actual.get("total_rounds") if r["sport"] == "ufc" else h+a


def scores(rows, metric, *, closing_proxy=False):
    if not rows:
        return None
    loss = (lambda x, y: (x-y)**2) if metric == "win" else (lambda x, y: abs(x-y))
    errors = {name: [] for name in ("market", "model", "blend15")}
    days = set()
    for v, target, day in rows:
        days.add(day)
        for name, pred in (("market", v["market"]), ("model", v["model"]),
                           ("blend15", blend(v["model"], v["market"], WEIGHT, metric == "win"))):
            errors[name].append(loss(pred, target))
    av = {name: mean(values) for name, values in errors.items()}
    return {"n": len(rows), "days": len(days), "score": ("squared probability gap" if closing_proxy else "home-win Brier") if metric == "win" else "MAE",
            "errors": {name: round(x, 6) for name, x in av.items()},
            "blend_gain": round(av["market"]-av["blend15"], 6),
            "sample_status": "review_required" if len(rows) >= MIN_GAMES and len(days) >= MIN_DAYS else "insufficient"}


def summarize(records):
    groups = defaultdict(lambda: {"observations": 0, "actual": [], "close": [], "paired": [], "direction": []})
    for r in records.values():
        day = iso(r["start_utc"]).date().isoformat()
        close = r["windows"].get("near_close", {})
        for bucket, metrics in r["windows"].items():
            for metric, v in metrics.items():
                g = groups[(r["sport"], v["model_version"], bucket, metric)]
                g["observations"] += 1
                y = outcome(r, metric, v)
                if finite(y):
                    g["actual"].append((v, y, day))
                c = close.get(metric)
                if (bucket != "near_close" and c and c["three_way"] == v["three_way"]
                        and iso(c["captured_at"]) > iso(v["captured_at"])
                        and iso(c["observed_at"]) > iso(v["observed_at"])):
                    g["close"].append((v, c["market"], day))
                    if finite(y):
                        g["paired"].append((v, y, day, c["market"]))
                    gap, move = v["model"]-v["market"], c["market"]-v["market"]
                    if abs(gap) > 1e-9 and abs(move) > 1e-9:
                        g["direction"].append(gap*move > 0)
    rows = []
    for (sport, version, bucket, metric), g in sorted(groups.items()):
        d = g["direction"]
        paired = scores([p[:3] for p in g["paired"]], metric)
        if paired:
            paired["errors"]["near_close_market"] = round(mean(
                (c-y)**2 if metric == "win" else abs(c-y) for _, y, _, c in g["paired"]), 6)
        rows.append({"sport": sport, "model_version": version, "window": bucket, "metric": metric,
                     "observations": g["observations"], "actual": scores(g["actual"], metric),
                     "near_close": scores(g["close"], metric, closing_proxy=True),
                     "actual_paired_with_close": paired,
                     "direction": {"moved": len(d), "toward_model": sum(d),
                                   "fraction": round(mean(d), 4) if d else None}})
    return {"games": len(records), "graded": sum(bool(r.get("result")) for r in records.values()),
            "rows": rows, "method": "Latest verified observation in fixed pregame windows; market line or fair home-win probability; 15% shadow blend. Near-close proxy is not a result or executable odds. No automatic promotion."}


def markdown(summary):
    lines = ["## When does our model add value?", "",
             f'{summary["games"]} games recorded; {summary["graded"]} have results. Research only.',
             "Positive gain means the fixed 15% blend had lower error than the same-time market.",
             "Closing proxy is the last eligible quote in the final 30 minutes; it is not the result or a return on bets.",
             "", "| Sport | Model version | Time before start | Metric | Graded n | Outcome gain | Matched closing n | Closing-proxy gain | Moves toward model |",
             "|---|---|---|---|---:|---:|---:|---:|---:|"]
    def gain(v):
        return f'{v["blend_gain"]:+.4f}' if v else "—"
    for r in summary["rows"]:
        a, c, d = r["actual"], r["near_close"], r["direction"]
        lines.append(f'| {r["sport"]} | {r["model_version"]} | {r["window"]} | {r["metric"]} | '
                     f'{a["n"] if a else 0} | {gain(a)} | {c["n"] if c else 0} | {gain(c)} | '
                     f'{d["toward_model"]}/{d["moved"]} |')
    lines += ["", "At least 200 games across 30 UTC game dates per group are required for manual review, not automatic promotion.",
              "Accuracy is mean absolute error for points and binary Brier error for home wins (including soccer draws as no home win).",
              "The JSON also includes identical-game outcome comparisons against the near-close market.", ""]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dashboard", type=Path, required=True)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--summary", type=Path, help="Optional human-readable research report")
    args = p.parse_args()
    ledger = json.loads(args.ledger.read_text()) if args.ledger.exists() else {}
    result = update(json.loads(args.dashboard.read_text()), ledger, datetime.now(timezone.utc))
    tmp = args.ledger.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, allow_nan=False, separators=(",", ":"))+"\n")
    tmp.replace(args.ledger)
    if args.summary:
        args.summary.write_text(markdown(result["summary"]))
    print("Timing review:", result["summary"]["games"], "games;", result["summary"]["graded"], "graded")


if __name__ == "__main__":
    main()
