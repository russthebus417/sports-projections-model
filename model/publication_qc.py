"""Final publication checks for the mixed pro/college dashboard.

Missing data is allowed (and counted); malformed or contradictory data is not.
Do not recompute picks, probabilities, or model weights here.
"""
import argparse
import json
import math
from pathlib import Path

COLLEGE = {"ncaaf", "ncaab"}
ADDED = COLLEGE | {"soccer", "ufc"}     # built by their own scripts after the main four sports
FIELDS = {"degraded": "degraded", "stale_quotes": "stale", "missing_odds": "missing_odds"}


def finite(x):
    return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)


def validate(dash):
    cards = dash["slate"]
    meta = dash["meta"]
    errors = []
    seen = set()
    for card in cards:
        sport = card.get("sport")
        key = (sport, card.get("event_id"))
        label = "/".join(str(x) for x in key)
        if key in seen:
            errors.append(f"{label}: duplicate game")
        seen.add(key)
        proj = card.get("proj") or {}
        h, a, m, t = (proj.get(k) for k in ("home_score", "away_score", "margin_home", "total"))
        if all(finite(x) for x in (h, a, m, t)):
            if abs(h - a - m) > .05 or abs(h + a - t) > .05:
                errors.append(f"{label}: projected scores disagree with margin/total")
        win = proj.get("home_win_prob")
        if win is not None and (not finite(win) or not 0 <= win <= 1):
            errors.append(f"{label}: invalid home win probability")
        for market in card.get("markets") or []:
            kind = market.get("market")
            for field, ka, kb, kd in (("model", "prob_a", "prob_b", "prob_draw"),
                                      ("consensus", "fair_prob_a", "fair_prob_b", "fair_prob_draw"),
                                      ("market_informed", "prob_a", "prob_b", "prob_draw")):
                source = market.get(field) or {}
                pa, pb, pd = source.get(ka), source.get(kb), source.get(kd)
                vals = (pa, pb) if pd is None else (pa, pb, pd)
                if any(x is not None and (not finite(x) or not 0 <= x <= 1) for x in vals):
                    errors.append(f"{label} {kind} {field}: invalid probability")
                elif pa is not None and pb is not None and abs(pa + pb + (pd if pd is not None else 0.0) - 1) > .002:
                    errors.append(f"{label} {kind} {field}: probabilities do not sum to one")
            if kind != "total":
                continue
            order = market.get("total_probability_order") or card.get("total_probability_order") or ("over_under" if sport in COLLEGE else meta.get("total_probability_order"))
            if order not in ("over_under", "under_over"):
                errors.append(f"{label}: unknown total probability order")
                continue
            # College's symmetric normal model must favor the side of its mean.
            # Pro simulations can be skewed, so do not impose that assumption.
            if sport in COLLEGE:
                line = (market.get("consensus") or {}).get("line")
                model = market.get("model") or {}
                over = model.get("prob_a" if order == "over_under" else "prob_b")
                if all(finite(x) for x in (t, line, over)) and abs(t-line) > .10 and (t-line)*(over-.5) < -.0001:
                    errors.append(f"{label}: college over/under probability reversed")
    if errors:
        raise ValueError("Publication quality checks failed:\n" + "\n".join(errors))
    meta["data_quality"] = {"games": len(cards), **{k: sum(c.get("data_quality_badge") == v for c in cards) for k, v in FIELDS.items()}}
    meta["publication_qc"] = {"status": "passed", "games_checked": len(cards), "checks": ["unique slate games", "score arithmetic", "probability bounds and sums", "college total direction"]}
    return dash


def drop_bad(dash):
    """One bad card from an added sport must not hold up every other sport's update."""
    keep, seen = [], set()
    for card in dash["slate"]:
        key = (card.get("sport"), card.get("event_id"))
        if card.get("sport") in ADDED:
            try:
                if key in seen:
                    raise ValueError("duplicate game")
                validate({"slate": [card], "meta": dict(dash["meta"])})
            except (ValueError, TypeError, AttributeError, KeyError) as e:
                print(f"::warning::Left out {key[0]} {key[1]}: {e}".replace("\n", " "))
                continue
        seen.add(key)
        keep.append(card)
    dropped = len(dash["slate"]) - len(keep)
    dash["slate"] = keep
    return dropped


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dashboard", type=Path, required=True)
    args = parser.parse_args()
    dash = json.loads(args.dashboard.read_text())
    dropped = drop_bad(dash)
    dash = validate(dash)
    dash["meta"]["publication_qc"]["left_out"] = dropped
    temp = args.dashboard.with_suffix(".qc.tmp")
    temp.write_text(json.dumps(dash, allow_nan=False, separators=(",", ":")) + "\n")
    temp.replace(args.dashboard)
    print("Publication QC passed:", dash["meta"]["publication_qc"]["games_checked"], "games")


if __name__ == "__main__":
    main()
