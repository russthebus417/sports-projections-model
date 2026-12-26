"""NHL/MLB research-only opponent-adjusted score forecasts.

The market is a comparison, never a training feature. The replay is exploratory:
its historical test windows have already been examined in earlier studies.
No forecasts or betting rules are changed by running this module.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from itertools import groupby
import json
import math
from pathlib import Path
import random
from statistics import mean

MARKETS = ("ml", "spread", "total")
SETTINGS = {
    "nhl": {"level": 2.90, "home": .10, "eta": .035, "baseline": "live",
            "alternative": "usual goalie+last season", "season": "season_end"},
    "mlb": {"level": 4.35, "home": .08, "eta": .025,
            "baseline": "pitcher+team last season", "alternative": "pitcher last season",
            "season": "season"},
}
WEIGHTS = (0.25, 0.50, 0.75, 1.0)


def clip(x, lo, hi):
    return max(lo, min(hi, x))


def game_id(value):
    return str(value).removesuffix(".0")


def opponent_scores(sport, games):
    """Estimate offense and defensive vulnerability on a log scoring-rate scale.

    Each update uses the residual against the *opponent-adjusted* expectation,
    with shrinkage toward league average, bounded updates, and offseason regression.
    All forecasts on one date are issued before any outcomes on that date are used.
    """
    cfg = SETTINGS[sport]
    attack, defense = defaultdict(float), defaultdict(float)
    level, prev = cfg["level"], None
    out = {}
    seen = set()
    games = sorted(games, key=lambda g: (g["game_date"], game_id(g["game_id"])))
    for day, batch in groupby(games, key=lambda g: g["game_date"]):
        batch = list(batch)
        season = batch[0][cfg["season"]]
        if season != prev:
            for ratings in (attack, defense):
                for t in ratings:
                    ratings[t] *= .50
            level = .5 * level + .5 * cfg["level"]
            prev = season
        step_a, step_d, actual = defaultdict(list), defaultdict(list), []
        for g in batch:
            gid = game_id(g["game_id"])
            if gid in seen:
                raise ValueError(f"Duplicate game {gid}")
            seen.add(gid)
            h, a = g["home_abbr"], g["away_abbr"]
            base_h = level * math.exp(attack[h] + defense[a]) + cfg["home"]
            base_a = level * math.exp(attack[a] + defense[h]) - cfg["home"]
            # The NHL distribution adds its own overtime/empty-net effects.
            # Learn ratings on final scores; separately learn a small fixed scale
            # to remove the average final-score inflation in the input.
            scale = .95 if sport == "nhl" else .99
            out[gid] = (max(.8, base_h * scale), max(.8, base_a * scale))
            hs, az = float(g["home_score"]), float(g["away_score"])
            if not (math.isfinite(hs) and math.isfinite(az) and min(hs, az) >= 0):
                raise ValueError(f"Invalid final scores for {gid}")
            for t, opp, score, pred in ((h, a, hs, base_h), (a, h, az, base_a)):
                res = clip((score - pred) / max(pred, 1.0), -1.5, 1.5)
                step_a[t].append(res)
                step_d[opp].append(res)
                actual.append(score)
        for ratings, changes in ((attack, step_a), (defense, step_d)):
            for t, deltas in changes.items():
                ratings[t] = clip(.995 * ratings[t] + cfg["eta"] * mean(deltas), -.40, .40)
        if actual:
            level = clip(.985 * level + .015 * mean(actual), cfg["level"] * .8, cfg["level"] * 1.2)
    return out


def logit(p):
    p = clip(float(p), .0001, .9999)
    return math.log(p / (1 - p))


def mix(a, b, w):
    return 1 / (1 + math.exp(-((1 - w) * logit(a) + w * logit(b))))


def losses(p, y):
    p = clip(p, .0001, .9999)
    return (p - y) ** 2, -(y * math.log(p) + (1-y) * math.log1p(-p))


def scores(rows, key):
    values = [losses(r[key], r["y"]) for r in rows]
    return {"brier": round(mean(x[0] for x in values), 6),
            "log_loss": round(mean(x[1] for x in values), 6)}


def paired_ci(rows, comparison, seed=721, count=2000):
    """Cluster by date; report gains (positive is an improvement)."""
    batches = defaultdict(list)
    for r in rows:
        a, b = losses(r[comparison], r["y"]), losses(r["selected"], r["y"])
        batches[r["date"]].append((a[0]-b[0], a[1]-b[1]))
    days = [tuple(sum(x[i] for x in batch) for i in range(2)) + (len(batch),)
            for batch in batches.values()]
    rng = random.Random(seed)
    vals = [[], []]
    for _ in range(count):
        sample = rng.choices(days, k=len(days))
        n = sum(x[2] for x in sample)
        for i in range(2):
            vals[i].append(sum(x[i] for x in sample) / n)
    return {k: [round(sorted(v)[int(count * q)], 6) for q in (.025, .975)]
            for k, v in zip(("brier", "log_loss"), vals)}


def compare_market(rows, market, baseline, alternative, cutoff):
    """Select one candidate on strictly earlier outcomes, score later outcomes once."""
    cand = [(name, w) for name in ("opponent", alternative) for w in WEIGHTS]
    eligible = []
    for r in rows:
        keys = [baseline, alternative, "opponent"]
        if market not in r["y"] or market not in r["pc"]:
            continue
        if any(market not in r["models"].get(name, {}) for name in keys):
            continue
        p = {name: r["models"][name][market] for name in keys}
        y, pc = r["y"][market], r["pc"][market]
        if not all(math.isfinite(v) and 0 <= v <= 1 for v in [*p.values(), pc]) or y not in (0, 1):
            continue
        eligible.append({"date": r["date"], "y": y, "baseline": p[baseline],
                         "market": pc, **p})
    train = [r for r in eligible if r["date"] < cutoff]
    test = [r for r in eligible if r["date"] >= cutoff]
    n_days = len({r["date"] for r in test})
    if len(train) < 200 or len(test) < 100 or n_days < 20:
        return {"status": "insufficient_data", "training": len(train), "test": len(test), "test_days": n_days}
    # Zero weight is deliberately included: baseline wins unless a candidate
    # improves BOTH proper scoring rules on the development period.
    base_bs, base_ll = (mean(losses(r["baseline"], r["y"])[i] for r in train) for i in range(2))
    eligible_candidates = []
    for name, w in cand:
        bs, ll = (mean(losses(mix(r["baseline"], r[name], w), r["y"])[i] for r in train) for i in range(2))
        if bs < base_bs and ll < base_ll:
            eligible_candidates.append((ll, bs, name, w))
    _, _, name, w = min(eligible_candidates, default=(base_ll, base_bs, "opponent", 0.0))
    for r in test:
        r["selected"] = mix(r["baseline"], r[name], w) if w else r["baseline"]
    metrics = {key: scores(test, key) for key in ("baseline", "selected", "market", "opponent", alternative)}
    ci = {key: paired_ci(test, key) for key in ("baseline", "market")}
    better_base = w > 0 and all(v[0] > 0 for v in ci["baseline"].values())
    better_market = w > 0 and all(v[0] > 0 for v in ci["market"].values())
    return {"status": "exploratory_only", "training": len(train), "test": len(test),
            "test_days": n_days, "selection": {"variant": name if w else "baseline", "weight": w},
            "scores": metrics, "gain_ci95": ci, "clear_gain_over_baseline": better_base,
            "clear_gain_over_market": better_market, "promotion": False}


def run(sport):
    from backtest import historical_data as H
    from research import full_model_study as F
    settings = SETTINGS[sport]
    loader, replay = (H.load_multiseason_nhl, F.nhl_rows) if sport == "nhl" else (H.load_multiseason_mlb, F.mlb_rows)
    forecasts = opponent_scores(sport, loader().to_dict("records"))
    rows = replay()
    joined = []
    used = set()
    for r in rows:
        gid = game_id(r["game_id"])
        if gid in used:
            raise ValueError(f"Duplicate replay {gid}")
        used.add(gid)
        if gid not in forecasts:
            continue
        r["models"]["opponent"] = F.probs(sport, *forecasts[gid], r["odds"])
        joined.append(r)
    if len(joined) < 0.95 * len(rows) or not joined:
        raise ValueError(f"Replay join coverage too low: {len(joined)}/{len(rows)}")
    return {"sport": sport, "baseline": settings["baseline"], "alternative": settings["alternative"],
            "cutoff": F.TEST_START[sport], "replay_rows": len(rows), "joined": len(joined),
            "limitations": [
                "Historical test windows have been used previously; exploratory, not new untouched evidence.",
                "Replay approximates the live engine, not identical live forecasts.",
                "No verified archives of historical pregame injection times. MLB probable pitchers and park factors may be retrospective.",
                "Closing-proxy odds used for grading only; not proof of achievable prices or profitability.",
                "No automatic promotion; future immutable prospective forecasts must validate a winner.",
            ],
            "markets": {m: compare_market(joined, m, settings["baseline"], settings["alternative"], F.TEST_START[sport]) for m in MARKETS}}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("sport", choices=SETTINGS)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    report = run(args.sport)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)
