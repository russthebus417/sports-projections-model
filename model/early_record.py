"""Observe lines at actual feed checks. Separate research only, never publish a pick."""
from __future__ import annotations

import argparse
import gzip
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import clv_gate
from early_study import CUTS, MAX_HOURS, MIN_GAMES, NEAR, PRICE, VERSION, evaluate, rules
from price_watch import ET, dec, finite, logit_mean, rows, when, write

STAGES = (24., 6., 2., 1., .5, 5 / 60)
SPORTS = {"nba", "nfl", "nhl", "mlb", "ncaaf", "ncaab"}
MAX_GAP = timedelta(hours=MAX_HOURS)


def quote(pairs, line, up):
    # Stored in home-margin / total coordinates, always high side first.
    offers = [dict(book=b, price=p if up else o, opposite=o if up else p,
                   captured_at=t, updated_at=u)
              for b, number, p, o, t, u in pairs if number == line]
    return max(offers, key=lambda x: dec(x["price"]), default={})


def offered(pairs, middle, ours):
    """The line to study: the one nearest the middle that a book really has. The middle of 220 and 221 is 220.5, which nobody can bet, and with one or two
    books up that is common. Ties go to the line more books have, then to the one closer to our number, so a tie never flatters us."""
    counts = {}
    for _, number, *_ in pairs:
        counts[number] = counts.get(number, 0) + 1
    return min(counts, key=lambda n: (abs(n - middle), -counts[n], abs(n - ours), n), default=middle)


def look(c, market, up=None):
    m = next((x for x in c.get("markets") or [] if x["market"] == market), None)
    total = market == "total"
    line = ((m or {}).get("consensus") or {}).get("line")
    ours = (c.get("proj") or {}).get("total" if total else "margin_home")
    if not finite(line) or not finite(ours) or (total and line <= 0):
        return None
    line = line if total else -line
    opened = (c.get("movement") or {}).get(market+"_open")
    pairs, chance = [], {}
    for book, bline, pa, q in rows(m):
        if not book or q["a"].get("line") != (bline if total else -bline):
            continue
        high, low = (q["a"], q["b"]) if total else (q["b"], q["a"])
        number = bline if total else -bline
        pairs.append([book, number, high["price"], low["price"], q.get("captured_at"), q.get("updated_at")])
        chance[book] = number, pa if total else 1-pa
    line = offered(pairs, line, ours)
    fair = {b: p for b, (number, p) in chance.items() if number == line}
    x = {"line": line, "ours": ours, "pairs": pairs, "version": c.get("model_version"),
         "projection_at": c.get("snapshot_captured_at"), **quote(pairs, line, ours > line if up is None else up)}
    if finite(opened):
        x["open"] = opened if total else -opened
    if len(fair) >= 2:
        x["p_high"] = logit_mean(list(fair.values()))
    return x


def eligible(g, m, f):
    cut = CUTS.get((g["sport"], m))
    return bool(cut and abs(f["ours"] - f["line"]) >= cut
                and (g["sport"] != "ncaab" or f.get("min_games", 0) >= MIN_GAMES)
                and abs(f.get("open", f["line"]) - f["line"]) <= NEAR
                and (dec(f.get("price")) or 0) >= dec(PRICE))


def follow(g, market, first, x):
    """Recheck the original side and exact number, even if our opinion flips."""
    up = first["ours"] > first["line"]
    offer = quote(x.get("pairs", []), first["line"], up)
    price = dec(offer.get("price")) or 0
    check = {"t": x["t"], "minutes": round((when(x["t"]) - when(first["t"])).total_seconds()/60, 2),
             **offer, "available": price >= dec(PRICE),
             "same_or_better": bool(first.get("price") and price >= dec(first["price"]))}
    history = g.setdefault("follow", {}).setdefault(market, {})
    history.setdefault("next", check)
    if check["available"]:
        history["last_available"] = check
    else:
        history.setdefault("first_unavailable", check)


def observe(g, c, market, now, log):
    check = c.get("odds_check") or {}
    at = when(check.get("at") or c.get("snapshot_captured_at"))
    previous = g.setdefault("seen", {}).get(market)
    if not at or at > now or at >= when(g["start"]) or (previous and at <= when(previous)):
        return
    stamp = at.astimezone(timezone.utc).isoformat()
    f = g["first"].get(market)
    x = look(c, market, f["ours"] > f["line"] if f else None)
    empty = market in check.get("empty", []) and check.get("id") is not None
    if not x and not check:
        return
    # Don't count a cached snapshot, a feed outage or an invalid pair as a missed price.
    if check and not empty and x and check.get("at") and any(
            captured and when(captured) != at for *_, captured, _ in x["pairs"]):
        return
    g["seen"][market] = stamp
    blank = g.setdefault("blank", {}).pop(market, None)
    if not x or (empty and f and f.get("id") == check["id"]):
        # A rejected quote, failed request or unavailable projection is not a blank.
        if empty:
            g["blank"][market] = {"t": stamp, "id": check["id"]}
        g["last"].pop(market, None)
        if empty and f and f.get("id") == check.get("id"):
            follow(g, market, f, {"t": stamp})
        log[market] = {"t": stamp, "empty": empty, "id": check.get("id")}
        return
    left = (when(g["start"]) - at).total_seconds() / 3600
    x.update(t=stamp, left=round(left, 3), id=check.get("id"))
    if not f:
        fresh = bool(blank and blank["id"] == check.get("id") and not empty
                     and at - when(blank["t"]) <= MAX_GAP)
        f = g["first"][market] = dict(x, fresh=fresh, prior=blank, min_games=c.get("min_games_played") or 0)
        f["eligible"] = eligible(g, market, f)
    elif check and not empty and x["pairs"] and f.get("id") == check.get("id"):
        follow(g, market, f, x)
    if x.get("p_high") and left <= 1:
        g.setdefault("close", {})[market] = x
    g["last"][market] = x
    log[market] = {**x, "min_games": f["min_games"], "eligible": f["eligible"], "fresh": f["fresh"]}
    for h in STAGES:
        if left <= h:
            stage = g["at"].setdefault(f"{h:.2g}", {"left": round(left, 2)})
            stage.setdefault(market, x)


def grade(g, m, f):
    up = f["ours"] > f["line"]
    total = m == "total"
    h, a = g["score"]
    diff = ((h + a if total else h - a) - f["line"]) * (1 if up else -1)
    history = g.get("follow", {}).get(m, {})
    nxt = history.get("next", {})
    close = g.get("close", {}).get(m)
    def value(entry):
        if not close:
            return None
        # clv_gate expects the selected team's handicap, not home margin.
        sign = 1 if total or not up else -1
        return clv_gate.game_value({"sport": g["sport"], "market": m, "side": "over" if up else "under",
            "line": sign*f["line"], "price": entry["price"], "flagged_at": entry["t"], "start_utc": g["start"],
            "close": {"line": sign*close["line"], "captured_at": close["t"],
                      "p": close["p_high"] if up else 1-close["p_high"]}})
    def profit(entry):
        return dec(entry["price"]) - 1 if diff > 0 else -1 if diff < 0 else 0
    last = g["last"].get(m)
    moved = (last["line"] - f["line"]) * (1 if up else -1) if last and last["t"] != f["t"] else None
    return {"day": when(g["start"]).astimezone(ET).date().isoformat(), "entry": f["t"],
            "last_available_minutes": history.get("last_available", {}).get("minutes"),
            "first_unavailable_minutes": history.get("first_unavailable", {}).get("minutes"),
            "minutes": nxt.get("minutes"), "profit": profit(f), "cv": value(f), "moved": moved, "checked": bool(nxt),
            "first": {k: f.get(k) for k in ("line", "ours", "book", "price", "opposite")},
            "available": nxt.get("available", False), "same_price": nxt.get("same_or_better", False),
            "next_profit": profit(nxt) if nxt.get("available") else None,
            "next_cv": value(nxt) if nxt.get("available") else None}


def watch(games, now):
    out = []
    for key, g in games.items():
        if "score" in g or when(g["start"]) <= now:
            continue
        for m, f in g["first"].items():
            x = g["last"].get(m)
            if not f["eligible"] or not x or now - when(x["t"]) > MAX_GAP:
                continue
            up = f["ours"] > f["line"]
            if (not eligible(g, m, {**x, "min_games": f["min_games"]}) or abs(x["line"] - f["line"]) > NEAR
                    or (x["ours"] > x["line"]) != up or abs(x["line"] - f.get("open", f["line"])) > NEAR):
                continue
            side = ("Over" if up else "Under") if m == "total" else g["home" if up else "away"]
            out.append({"game": key, "sport": g["sport"], "away": g["away"], "home": g["home"],
                        "start_utc": g["start"], "market": m, "side": side, "first": f["line"],
                        "now": x["line"], "ours": x["ours"], "gap": round(abs(x["ours"]-x["line"]), 1),
                        "seen": f["t"], "fresh": f["fresh"], "checked": x["t"], "book": x["book"], "price": x["price"]})
    return sorted(out, key=lambda x: (x["start_utc"], -x["gap"]))


def summarize(saved, stamp):
    records, studies = {}, {}
    for k, by_game in saved["results"].items():
        group = list(by_game.values())
        values = [r["profit"] for r in group]
        moves = [r["moved"] for r in group if r["moved"] is not None]
        records[k] = {"w": sum(v > 0 for v in values), "l": sum(v < 0 for v in values),
                      "p": values.count(0), "units": round(sum(values), 4), "n": len(moves),
                      "moved": sum(moves), "toward": sum(v > 0 for v in moves), "against": sum(v < 0 for v in moves)}
        if k.endswith(":fresh"):
            studies[k] = evaluate(saved.setdefault("plans", {}).setdefault(k, {}), group, stamp)
    saved.update(record=records, studies=studies)


def changed(g, m, x):
    """Only log what is new. A repeat of the same lines, prices and forecast says nothing the working file doesn't already hold, and most checks are repeats."""
    mark = [x.get("empty"), x.get("line"), x.get("ours"), x.get("eligible"), sorted(p[:4] for p in x.get("pairs", []))]
    if g.setdefault("logged", {}).get(m) == mark:
        return False
    g["logged"][m] = mark
    return True


def pack(folder, today):
    """Finished days of the log are compressed, to about a tenth of the size."""
    for path in sorted(folder.glob("*.jsonl")):
        if path.stem < today:
            path.with_suffix(".jsonl.gz").write_bytes(gzip.compress(path.read_bytes(), mtime=0))
            path.unlink()


def update(saved, dash, more, now, log=None):
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    if not saved:
        saved.update(version=VERSION, rules=rules(), since=stamp, games={}, results={})
    if saved.get("version") != VERSION or saved.get("rules") != rules():
        raise ValueError("Archive and version the study before changing the locked rules")
    games = saved["games"]
    for d in [*more, {"games": dash.get("slate")}]:
        for c in (d.get("checks") or []) + (d.get("games") or []):
            start = when(c.get("start_utc"))
            if c.get("sport") not in SPORTS or not start or start <= now or c.get("result") or c.get("carried_snapshot"):
                continue
            key = f"{c['sport']}:{c['event_id']}"
            g = games.setdefault(key, {"sport": c["sport"], "away": c["away"]["abbr"], "home": c["home"]["abbr"],
                                       "first": {}, "at": {}, "last": {}})
            if "score" in g:
                continue
            g["start"] = start.isoformat()
            observed = {}
            for m in (["total"] if c["sport"] in ("nhl", "mlb") else ["spread", "total"]):
                observe(g, c, m, now, observed)
            if log is not None:
                observed = {m: x for m, x in observed.items() if changed(g, m, x)}
            if observed and log is not None:
                log.append({"game": key, "start": g["start"], "away": g["away"], "home": g["home"],
                            "recorded": stamp, **observed})
    for box in ("recent", "slate"):
        for c in dash.get(box) or []:
            key = f"{c.get('sport')}:{c.get('event_id')}"
            g, r = games.get(key), c.get("result") or {}
            if not g or "score" in g or not (finite(r.get("home_score")) and finite(r.get("away_score"))):
                continue
            g["score"] = [r["home_score"], r["away_score"]]
            for m, f in g["first"].items():
                if f["eligible"]:
                    group = f"{g['sport']}:{m}:" + ("fresh" if f["fresh"] else "unknown")
                    saved["results"].setdefault(group, {})[key] = grade(g, m, f)
            if log is not None:
                log.append({"game": key, "recorded": stamp, "score": g["score"]})
    # Full observation logs and graded rows persist beyond this working window.
    saved["games"] = {k:g for k,g in games.items() if now - when(g["start"]) < timedelta(days=10)}
    saved.update(updated_at=stamp, watch=watch(saved["games"], now))
    summarize(saved, stamp)
    return saved


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    saved = read(a.out)
    if saved and "version" not in saved:
        archive = a.data_dir / "early_lines_v1.json"
        if archive.exists() and read(archive) != saved:
            raise ValueError("Refusing to overwrite previous study")
        write(archive, saved, indent=None)
        saved = {}
    if saved.get("version") == "early_v2":
        # The line rule changed before any new line had been seen. Keep what was checked and seen, so tomorrow's openers still count.
        if any(k.endswith(":fresh") for k in saved.get("results", {})) or any(f.get("fresh") for g in saved["games"].values() for f in g["first"].values()):
            raise ValueError("New lines were already counted under the old rules: archive that study first")
        write(a.data_dir / "early_lines_v2.json", saved, indent=None)
        saved.update(version=VERSION, rules=rules(), since=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    college = read(a.data_dir / "college.json")
    more = [read(a.data_dir / name) for name in ("ahead.json", "college_preview.json")]
    more.extend({"checks": college.get(s, {}).get("checks")} for s in ("ncaab", "ncaaf"))
    now, log = datetime.now(timezone.utc), []
    update(saved, read(a.dashboard), more, now, log)
    if log:
        folder = a.data_dir / "early_observations"
        folder.mkdir(exist_ok=True)
        pack(folder, str(now.date()))
        with (folder / f"{now.date()}.jsonl").open("a") as file:
            for item in log:
                print(json.dumps(item, separators=(",", ":")), file=file)
    write(a.out, saved, indent=None)
    write(a.data_dir / "early_watch.json", {k:saved[k] for k in ("version","rules","updated_at","since","watch","record","studies")}, indent=None)
    print(f"Opening study {VERSION}: {len(saved['games'])} games, {len(saved['watch'])} on watch")


if __name__ == "__main__":
    main()
