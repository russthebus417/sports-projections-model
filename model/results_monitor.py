"""Read-only public Results report from immutable forecast and posted-play ledgers.

Every refresh recomputes from the full ledgers (not the 500-item website log).
The report does not modify a prediction, model weight, or play-selection rule.
Calendar ranges use Eastern game dates, never settlement dates.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from forecast_tracker import blend, diagnostic_scores, finite, iso, probability, write
import soccer_outcomes as soccer

ET = ZoneInfo("America/New_York")
MIN_GAMES, MIN_DAYS = 200, 30
CATEGORIES = ("model_props", "main_price", "prop_price", "early", "wind")


def date_of(t):
    t = iso(t)
    return t.astimezone(ET).date() if t else None


def winner_pick(v):
    if isinstance(v, list):
        return soccer.pick(v)
    return int(v > .5) if v != .5 else None


def metric_row(sport, metric, v, result):
    h, a = result.get("home"), result.get("away")
    if not all(finite(x) and x >= 0 for x in (h, a)):
        return None
    raw, market = v.get("model"), v.get("market")
    if metric == "margin":
        if sport == "ufc":
            return None
        y = h-a
    elif metric == "total":
        y = result.get("total_rounds") if sport == "ufc" else h+a
    elif metric == "win":
        y = soccer.outcome(h, a) if sport == "soccer" else int(h>a) if h != a else None
    else:
        return None
    if y is None or not all(finite(x) for x in (raw, market, y)):
        return None
    if metric == "win" and sport == "soccer":
        raw = v.get("model3")
        market = v.get("market3")
        if not isinstance(raw, list) or not isinstance(market, list) or len(raw) != 3 or len(market) != 3:
            return None
        raw, market = soccer.triplet(*raw), soccer.triplet(*market)
        if raw is None or market is None:
            return None
        test = soccer.blend_triplets(raw, market, .15)
        loss = lambda x: 100*soccer.loss(x, y)
    else:
        if metric == "win" and not (probability(raw) and probability(market)):
            return None
        test = blend(raw, market, .15, metric == "win")
        loss = (lambda x: 100*(x-y)**2) if metric == "win" else (lambda x: abs(x-y))
    em, eb, ex = loss(raw), loss(market), loss(test)
    mp, bp = (winner_pick(raw), winner_pick(market)) if metric == "win" else (None, None)
    return {"model": em, "books": eb, "mix": ex,
            "closer": int(em < eb-1e-9), "books_closer": int(eb < em-1e-9),
            "ties": int(abs(em-eb) <= 1e-9), "model_picks": int(mp is not None),
            "model_hits": int(mp is not None and mp == y), "books_picks": int(bp is not None),
            "books_hits": int(bp is not None and bp == y),
            "model_bias": raw-y if metric != "win" else 0.0,
            "books_bias": market-y if metric != "win" else 0.0}


def forecast_rows(ledger, now):
    for key, game in (ledger.get("games") or {}).items():
        start, day = iso(game.get("start_utc")), date_of(game.get("start_utc"))
        sport = game.get("sport")
        if not start or not day or not sport:
            continue
        result = game.get("result") or {}
        metrics = []
        for metric, v in (game.get("metrics") or {}).items():
            cap, rec = iso(v.get("captured_at")), iso(v.get("recorded_at"))
            if not cap or not rec or not cap <= rec < start:
                continue
            score = metric_row(sport, metric, v, result) if now >= start else None
            if score:
                metrics.append((metric, v.get("model_version") or "unrecorded", score))
        prices, factors = diagnostic_scores(game) if now >= start else ({}, {})
        yield {"key": key, "sport": sport, "day": day, "metrics": metrics, "prices": prices, "factors": factors,
               "finished": bool(result) and start <= now, "overdue": not result and now-start > timedelta(hours=6)}


def decimal(price):
    if not finite(price) or abs(price) < 100:
        return None
    return 1 + (price/100 if price > 0 else -100/price)


def pick_rows(watch, props, now):
    for group, category in (("bets", "main_price"), ("prop_bets", "prop_price"), ("early", "early"), ("wind", "wind")):
        for b in watch.get(group) or []:
            yield b, category, bool(b.get("held")), b.get("game"), b.get("sport"), b.get("start_utc"), b.get("flagged_at")
    # The permanent posted ledger is authoritative once a game is graded.
    # The active clv_picks map covers ungraded games only, avoiding duplication.
    posted, paused = props.get("posted") or {}, props.get("paused_plays") or {}
    for source, held in ((posted, False), (paused, True)):
        for key, g in source.items():
            for b in g.get("plays") or []:
                yield b, "model_props", held, key, key.split(":")[0], g.get("start"), b.get("entry")
    for key, g in (props.get("games") or {}).items():
        if key in posted or key in paused:
            continue
        for b in (g.get("clv_picks") or {}).values():
            yield b, "model_props", bool(b.get("held")), key, key.split(":")[0], g.get("start"), b.get("entry")


def play_rows(watch, props, now):
    for b, category, held, key, sport, start_raw, entry_raw in pick_rows(watch, props, now):
        start, entry, day = iso(start_raw), iso(entry_raw), date_of(start_raw)
        d = decimal(b.get("price"))
        if not key or not sport or not start or not entry or not day or not entry < start or entry > now or d is None:
            continue
        status = str(b.get("status") or "open").lower()
        status = {"w": "w", "l": "l", "p": "p", "v": "void", "void": "void"}.get(status, "open")
        if start > now and status != "open":
            continue
        profit = d-1 if status == "w" else -1 if status == "l" else 0
        c = b.get("close") or {}
        closed = iso(c.get("captured_at") or c.get("at"))
        same = (c.get("line") == b.get("line"))
        # Only trust a later pregame saved quote. Price-watch records must also
        # have at least two contributing books, as in the strict CLV tracker.
        valid = (status in ("w","l","p") and closed is not None and entry < closed < start
                 and start-closed <= timedelta(minutes=60)
                 and (category == "model_props" or (finite(c.get("books")) and c["books"] >= 2)))
        edge = c["p"]*d-1 if valid and same and probability(c.get("p")) else None
        moved = None
        if valid and not same and all(finite(x) for x in (c.get("line"), b.get("line"))):
            # Price-watch spread/total and prop lines use the posted selection's direction.
            if b.get("market") == "spread":
                moved = b["line"] > c["line"]
            elif b.get("side") in ("over", "under"):
                moved = c["line"] > b["line"] if b["side"] == "over" else c["line"] < b["line"]
        yield {"sport": sport, "day": day, "category": category, "held": held, "game": key, "status": status,
               "profit": profit, "edge": edge, "moved": moved, "market": b.get("market") or b.get("stat") or "prop"}


def summarize(forecasts, plays):
    sports = {}
    def sport_block(s):
        return sports.setdefault(s, {"games": 0, "finished": 0, "paired_games": 0, "pending": 0, "overdue": 0,
                                    "accuracy": {}, "plays": {}})
    metric_groups = defaultdict(list)
    version_groups = defaultdict(list)
    play_groups = defaultdict(list)
    price_groups = defaultdict(list)
    factor_groups = defaultdict(list)
    for r in forecasts:
        s = sport_block(r["sport"])
        s["games"] += 1
        s["finished" if r["finished"] else "pending"] += 1
        s["overdue"] += int(r["overdue"])
        s["paired_games"] += int(bool(r["metrics"]))
        for metric, x in r["prices"].items():
            price_groups[r["sport"],metric].append(x)
        for name, x in r["factors"].items():
            factor_groups[r["sport"],name].append(x)
        for m, version, x in r["metrics"]:
            metric_groups[r["sport"], m].append((r["day"], x))
            version_groups[r["sport"], m, version].append((r["day"], x))
    def summarize_metric(rows):
        n = len(rows)
        d = {k: sum(v[k] for _, v in rows) for k in rows[0][1]}
        for k in ("model","books","mix","model_bias","books_bias"):
            d[k] = round(d[k]/n, 6)
        d.update(n=n, days=len({day for day,_ in rows}))
        return d
    for (sport,m), rows in metric_groups.items():
        sport_block(sport)["accuracy"][m] = summarize_metric(rows)
    for (sport, metric), rows in price_groups.items():
        n = len(rows)
        sport_block(sport).setdefault("price_accuracy", {})[metric] = {"n": n, **{
            k: round(sum(x[k] for x in rows)/n, 6) for k in ("model","market","posted_line")}}
    for (sport, name), rows in factor_groups.items():
        # Market comparison uses its own subset if prices are missing;
        # do not compare a different sample with the ablation.
        def group(rows):
            n = len(rows)
            return {"n":n, **{k:round(sum(x[k] for x in rows)/n,6)
                for k in rows[0] if k not in ("market","affected")}} if n else {"n":0}
        summary = group(rows)
        matched = [x for x in rows if "market" in x]
        if matched: summary["with_market"] = {**group(matched),"market":round(sum(x["market"] for x in matched)/len(matched),6)}
        if name == "cbb_mismatch": summary["affected"] = group([x for x in rows if x["affected"]])
        sport_block(sport).setdefault("factor_accuracy",{})[name] = summary
    evidence = []
    for (sport,m,version), rows in sorted(version_groups.items()):
        v = summarize_metric(rows)
        evidence.append({"sport":sport,"market":m,"version":version,"n":v["n"],"days":v["days"],
                         "model":v["model"],"books":v["books"],"mix":v["mix"],
                         "review_ready":version != "unrecorded" and v["n"]>=MIN_GAMES and v["days"]>=MIN_DAYS})
    for r in plays:
        sport_block(r["sport"])
        play_groups[r["sport"], r["category"], r["held"]].append(r)
    for (sport,category,held), rows in play_groups.items():
        counts = Counter(r["status"] for r in rows)
        graded = [r for r in rows if r["status"] in ("w","l","p")]
        games = Counter(r["game"] for r in graded)
        edge = [r["edge"] for r in graded if r["edge"] is not None]
        moved = [r["moved"] for r in graded if r["moved"] is not None]
        s = {"w":counts["w"],"l":counts["l"],"p":counts["p"],"void":counts["void"],"open":counts["open"],
             "units":round(sum(r["profit"] for r in graded),6),"games":len(games),
             "max_per_game":max(games.values(),default=0),"close_n":len(edge),"close_positive":sum(v>0 for v in edge),
             "close_sum":round(sum(edge),6),"moved_n":len(moved),"moved_positive":sum(moved)}
        sport_block(sport)["plays"][("tracked_" if held else "")+category] = s
    return {"sports":sports,"evidence":evidence}


def build(dash, forecast, watch, props, timing, now):
    as_of = now.astimezone(ET).date()
    forecasts = list(forecast_rows(forecast, now))
    plays = list(play_rows(watch, props, now))
    ranges = {"today":(as_of,as_of), "yesterday":(as_of-timedelta(days=1),as_of-timedelta(days=1)),
              "week":(as_of-timedelta(days=6),as_of), "month":(as_of-timedelta(days=29),as_of),
              "all":(None,as_of)}
    periods = {}
    for name,(start,end) in ranges.items():
        def included(r):
            return r["day"] <= end and (start is None or start <= r["day"])
        data = summarize([r for r in forecasts if included(r)], [r for r in plays if included(r)])
        periods[name] = {"from":start.isoformat() if start else None,"to":end.isoformat(),**data}
    return {"version":1,"generated_at":now.isoformat(),"sources":{
                "projections":(dash.get("meta") or {}).get("generated_at_et"),
                "forecasts":forecast.get("updated_at"),"price_watch":watch.get("updated_at"),
                "props":props.get("updated_at"),"timing":timing.get("updated_at")},
            "periods":periods,"timing":(timing.get("summary") or {}).get("rows") or [],
            "minimum_games":MIN_GAMES,"minimum_days":MIN_DAYS,
            "method":"Legacy posted-line comparisons and separate price-implied expected scores; immutable first pregame forecasts; all recorded prices in full ledgers; ET game dates. Test blend is research only; no automatic promotion."}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dashboard",required=True,type=Path)
    p.add_argument("--data-dir",required=True,type=Path)
    args=p.parse_args()
    dash=json.loads(args.dashboard.read_text())
    def load(name):
        path=args.data_dir/name
        return json.loads(path.read_text()) if path.exists() else {}
    report=build(dash,load("forecast_tracker.json"),load("price_watch.json"),load("prop_results.json"),load("timing_review.json"),datetime.now(timezone.utc))
    dash["results_monitor"]=report
    write(args.dashboard,dash)
    print("Results monitor:",len(report["periods"]["all"]["sports"]),"sports")


if __name__ == "__main__":
    main()
