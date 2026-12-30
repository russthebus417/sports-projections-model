"""Prospective opening-line study. One immutable pilot and one independent test per market."""
import math
from collections import defaultdict
from statistics import NormalDist, median

VERSION = "early_v3"      # v3 (Dec 30, 2026, before any new line had been seen): always a line a book really offers
MIN_GAMES, MAX_HOURS, NEAR = 5, 3, .5
CUTS = {("nba", "total"): 5, ("ncaab", "total"): 3, ("ncaaf", "spread"): 3, ("ncaaf", "total"): 3}
PRICE = -115
TARGET = .015
PILOT_N, PILOT_DAYS = 100, 20
FINAL_DAYS = 60
# Four one-sided tests. Design for 80% power against zero at +1.5%.
Z = NormalDist().inv_cdf(1 - .05 / len(CUTS))
POWER = NormalDist().inv_cdf(.8)


def rules():
    return {"version": VERSION, "gaps": {":".join(k): v for k, v in CUTS.items()},
            "min_ncaab_games": MIN_GAMES, "prior_hours": MAX_HOURS, "max_move": NEAR, "line": "nearest line a book offers",
            "close_minutes": 60, "close_books": 2, "price_limit": PRICE, "primary": "opening_clv",
            "pilot_n": PILOT_N, "pilot_days": PILOT_DAYS, "target": TARGET,
            "final_days": FINAL_DAYS, "one_sided_alpha": .05 / len(CUTS), "power": .8}


def estimate(rows, column):
    days = defaultdict(list)
    for r in rows:
        if r.get(column) is not None:
            days[r["day"]].append(r[column])
    n, k = sum(map(len, days.values())), len(days)
    mean = sum(map(sum, days.values())) / n if n else None
    se = None
    if k > 1:
        se = math.sqrt(k / (k - 1) * sum((sum(x) - len(x)*mean)**2 for x in days.values())) / n
    return {"n": n, "days": k, "mean": mean, "se": se,
            "lower": mean - Z*se if se is not None else None}


def report(rows):
    cv = estimate(rows, "cv")
    waits = [r["minutes"] for r in rows if r.get("minutes") is not None]
    losses = [r["first_unavailable_minutes"] for r in rows if r.get("first_unavailable_minutes") is not None]
    return {"observed_unavailable": len(losses),
            "median_minutes_until_seen_unavailable": median(losses) if losses else None,
            "median_minutes_to_next_check": median(waits) if waits else None,
            "closing_value": cv, "return": estimate(rows, "profit"),
            "next_closing_value": estimate(rows, "next_cv"), "next_return": estimate(rows, "next_profit"),
            "checked_again": sum(r["checked"] for r in rows),
            "available_again": sum(r["available"] for r in rows),
            "same_price_or_better": sum(r["same_price"] for r in rows)}


def evaluate(plan, rows, now):
    # Freeze membership on first crossing. Late box scores never change a frozen result.
    summary = {"all": report(rows), "phase": "Collecting"}
    if "pilot" not in plan:
        cv = summary["all"]["closing_value"]
        if cv["n"] >= PILOT_N and cv["days"] >= PILOT_DAYS and cv["se"] > 0:
            target = math.ceil(cv["n"] * (cv["se"] * (Z + POWER) / TARGET)**2)
            plan.update(locked_at=now, pilot=summary["all"], through=max(r["day"] for r in rows),
                        required=max(PILOT_N, target))
        else:
            return summary
    # Only games whose first observation postdates the lock can enter the test.
    new = [r for r in rows if r["day"] > plan["through"] and r["entry"] > plan["locked_at"]]
    test = report(new)
    cv = test["closing_value"]
    if cv["n"] >= plan["required"] and cv["days"] >= FINAL_DAYS:
        plan.setdefault("final", test)
    summary.update(plan)
    summary["phase"] = "Testing"
    if "final" not in plan:
        summary["progress"] = test
    else:
        cv = plan["final"]["closing_value"]
        summary["phase"] = "Promising" if cv["mean"] >= TARGET and cv["lower"] > 0 else "Target missed"
    return summary
