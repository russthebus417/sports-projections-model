"""Locked Top 5 test. No backfills, price substitutions or real wagers."""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import clv_gate
import prop_calibration as calibration
from price_watch import ET, dec, logit_mean, when, write
from models.nba_lineup import norm_name

VERSION = "five_v1"
WINDOWS = (("11:00",1), ("17:30",3), ("20:30",5))
MIN_EV = .02


def floor_price(p):
    """Worst whole American price still worth at least MIN_EV."""
    premium = (1+MIN_EV)/p - 1
    return math.ceil((premium*100 if premium >= 1 else -100/premium) - 1e-9)


def select(board, results, weights, now, day, previous, cap, cards):
    candidates = []
    paused = clv_gate.paused(results.get("kinds"))
    for key, picks in board["top"].items():
        info = board["game_info"].get(key)
        sport = key.split(":")[0]
        if not info or sport not in ("nba","nhl"):
            continue
        start = when(info["start_utc"])
        card = cards.get(key)
        if (not start or start.astimezone(ET).date().isoformat() != day or start-now < timedelta(minutes=30)
                or not card or card.get("carried_snapshot") or card.get("result") or when(card.get("start_utc")) != start):
            continue
        out = {norm_name(r["player"]) for r in card.get("injury_report") or []
               if str(r.get("status","")).lower() in ("out","inactive","doubtful","suspended","injured reserve","ir")}
        for t in picks:
            kind = sport+":"+t["stat"]
            player = board["games"].get(key,{}).get(t["player"],{})
            m = player.get("stats",{}).get(t["stat"],{})
            if (kind in paused or t.get("held") or t.get("sit",0) >= .25 or player.get("sit",0) >= .25
                    or norm_name(t["player"]) in out or m.get("line") != t["line"] or t["line"]%1 != .5):
                continue
            same = {b["book"]:b for b in m["books"] if b["line"] == t["line"] and dec(b["over"]) and dec(b["under"])}
            best = same.pop(t["book"],{})
            if best.get(t["side"]) != t["price"] or len(same) < 2:
                continue
            # Price against peers, excluding the book offering the entry.
            ps = [(1/dec(b[t["side"]]))/(1/dec(b["over"])+1/dec(b["under"])) for b in same.values()]
            market = logit_mean(ps)
            w = weights.get(kind,calibration.PRIOR)
            prob = market+w*(t["ours"]-market)
            ev = prob*dec(t["price"])-1
            if ev < MIN_EV or t["ours"] <= market:
                continue
            candidates.append({**{k:t[k] for k in ("team","player","line","stat","side","price","book","proj","ours")},
                "game":key,"sport":sport,"start":info["start_utc"],"away":info["away"],"home":info["home"],
                "entry":now.isoformat(timespec="seconds"),"quote_at":board["generated_at"],"peers":market,
                "weight":w,"probability":prob,"ev":ev,"limit":floor_price(prob)})
    chosen = []
    for t in sorted(candidates, key=lambda x:(-x["ev"],x["game"],x["player"],x["stat"])):
        if len(chosen) >= cap or len(previous)+len(chosen) >= 5:
            break
        if any(a["game"] == t["game"] or norm_name(a["player"]) == norm_name(t["player"]) for a in previous+chosen):
            continue
        chosen.append(t)
    return chosen


def grade(t, board, results, now, alpha):
    if "status" in t:
        return
    start, at = when(t["start"]), when(board.get("generated_at"))
    if at and when(t["entry"]) < at <= now < start and start-at <= timedelta(hours=1):
        m = board.get("games",{}).get(t["game"],{}).get(t["player"],{}).get("stats",{}).get(t["stat"],{})
        if m.get("n",0) >= 2 and m.get("p_over") and at > (when(t.get("close",{}).get("at")) or when(t["entry"])):
            t["close"] = {"line":m["line"], "at":board["generated_at"],
                          "p":m["p_over"] if t["side"] == "over" else 1-m["p_over"]}
    final = results.get("games",{}).get(t["game"],{}).get("final")
    if final is None and now-start < timedelta(days=14):
        return
    row = (final or {}).get(t["player"])
    actual = row.get(t["stat"]) if isinstance(row,dict) else None
    if actual is None:
        t["status"] = "V"
        t["reason"] = "Did not play" if row == "dnp" else "Result unavailable"
        return
    diff = (actual-t["line"])*(1 if t["side"]=="over" else -1)
    t.update(result=actual,status="W" if diff>0 else "L" if diff<0 else "P",
             profit=dec(t["price"])-1 if diff>0 else -1 if diff<0 else 0,
             cv=clv_gate.prop_value(t["sport"],t,t["start"],alpha))


def record(picks):
    scores = [t["profit"] for t in picks if "profit" in t]
    cv = [t["cv"] for t in picks if t.get("cv") is not None]
    return dict(w=sum(v>0 for v in scores),l=sum(v<0 for v in scores),p=scores.count(0),
                void=sum(t.get("status")=="V" for t in picks),units=round(sum(scores),4),
                roi=sum(scores)/len(scores) if scores else None,closed=len(cv),cv=sum(cv)/len(cv) if cv else None)


def update(saved, board, results, dash, now, archive=None):
    stamp = now.isoformat(timespec="seconds")
    day = now.astimezone(ET).date().isoformat()
    if not saved:
        saved.update(version=VERSION,since=stamp,days={},pending={},picks=[],locks={})
    if saved["version"] != VERSION:
        raise ValueError("Unexpected Top 5 ledger version")
    pending, days, picks = saved["pending"],saved["days"],saved["picks"]
    alpha = clv_gate.alphas()
    for k,g in list(pending.items()):
        final = results.get("games",{}).get(k,{}).get("final")
        if final is not None:
            if archive is not None:
                # The complete first forecasts remain auditable after prop_results
                # rotates the game out of its short-lived box score history.
                safe_name = k.replace(":", "-")
                if not safe_name.replace("-", "").isalnum():
                    raise ValueError("Invalid prop game identifier")
                write(archive / (safe_name + ".json"), dict(game=k, **g, final=final), indent=None)
            calibration.settle(days,g,final)
            del pending[k]
        elif now-when(g["start"]) > timedelta(days=14):
            del pending[k]
    for t in picks:
        grade(t,board,results,now,alpha)
    weights = calibration.fit(days,day)
    today = [t for t in picks if t["day"] == day]
    at = when(board.get("generated_at"))
    locks = saved["locks"].setdefault(day,{})
    if at and timedelta(0) <= now-at <= timedelta(minutes=15):
        for k,players in board["games"].items():
            sport = k.split(":")[0]
            start = when(board["game_info"].get(k,{}).get("start_utc"))
            if (sport not in ("nba","nhl") or not start or start <= now or
                    results.get("games",{}).get(k,{}).get("final") is not None):
                continue
            g = pending.setdefault(k,{"start":start.isoformat(),"day":start.astimezone(ET).date().isoformat(),"sample":{}})
            calibration.observe(g,sport,players,board["generated_at"],weights,alpha)
        cards = {f"{g['sport']}:{g['event_id']}":g for g in dash.get("slate",[])}
        # Do not consume the window with an unavailable board. A successful scan
        # with zero qualifying opportunities, however, locks an empty batch.
        for clock,cap in WINDOWS if board["games"] and board["top"] else ():
            opens = datetime.fromisoformat(day+"T"+clock).replace(tzinfo=ET)
            if clock in locks or not opens <= at <= now < opens+timedelta(hours=1):
                continue
            batch = select(board,results,weights,now,day,today,cap,cards)
            locks[clock] = {"at":stamp,"count":len(batch)}
            for t in batch:
                t.update(day=day,window=clock,rank=len(today)+1)
                today.append(t)
                picks.append(t)
    saved["updated_at"] = stamp
    return dict(version=VERSION,since=saved["since"],day=day,updated_at=stamp,windows=locks,today=today,
                recent=picks[-50:][::-1],calibration=calibration.report(days,weights),
                records={s:record([t for t in picks if s=="all" or t["sport"]==s]) for s in ("all","nba","nhl")})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir",type=Path,required=True)
    args = parser.parse_args()
    path = args.data_dir/"daily_five_state.json"
    saved = json.loads(path.read_text()) if path.exists() else {}
    board,results,dash = [json.loads((args.data_dir/f).read_text()) for f in ("props.json","prop_results.json","dashboard.json")]
    summary = update(saved, board, results, dash, datetime.now(timezone.utc), args.data_dir/"prop_calibration")
    write(path,saved,indent=None)
    write(args.data_dir/"daily_five.json",summary,indent=None)
    print(f"Daily Top 5: {len(summary['today'])} locked, {len(saved['pending'])} games under observation")


if __name__ == "__main__":
    main()
