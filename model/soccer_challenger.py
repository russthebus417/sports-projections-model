"""Prospective research, isolated from published soccer projections and plays.

Save one eligible pregame prediction per fixture and variant. Grade only exact
fixture identities with regulation-time league scores. Never backfill a forecast.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import json
import math
import os
from pathlib import Path

import soccer
import soccer_players
import soccer_xg
import soccer_availability as av
import forecast_pilot as pilot

VARIANTS = ("ridge2", "fpl_attack", "confirmed_xi_attack")
PROB = ("home_win_prob", "draw_prob", "away_win_prob")
SCORES = ("home_score", "away_score")
HORIZON = 48*3600
HISTORY_BUDGET = 48
LINEUP_BUDGET = 10


def projection(h, a):
    grid = soccer.score_matrix(h, a)
    ph = round(sum(p for i, row in enumerate(grid) for j, p in enumerate(row) if i > j), 4)
    pd = round(sum(row[i] for i, row in enumerate(grid)), 4)
    eh = round(sum(i*sum(row) for i, row in enumerate(grid)), 2)
    ea = round(sum(j*p for row in grid for j,p in enumerate(row)), 2)
    return dict(zip(PROB+SCORES, (ph, pd, round(1-ph-pd, 4), eh, ea)))


def comparable(p, q):
    return all(soccer.finite(p.get(k)) and abs(p[k]-q[k]) <= (.005 if k in PROB else .03) for k in PROB+SCORES)


def identity(g):
    return [str(g.get("event_id") or ""), (g.get("soccer") or {}).get("league_code"),
            str((g.get("home") or {}).get("team_id") or ""),
            str((g.get("away") or {}).get("team_id") or ""), av.stamp(g.get("start_utc"))]


def eligible(g, now):
    start = av.stamp(g.get("start_utc"))
    capture = av.stamp(g.get("snapshot_captured_at"))
    i = identity(g)
    return (g.get("sport") == "soccer" and g.get("game_state") == "pre" and not g.get("result")
            and not g.get("carried_forward") and not g.get("ahead") and all(i)
            and i[2] != i[3] and start is not None and capture is not None
            and 0 < start-now <= HORIZON and 0 <= now-capture <= 5400)


def market(g):
    for m in g.get("markets", []):
        if m.get("market") != "moneyline" or not m.get("three_way"):
            continue
        c = m.get("consensus") or {}
        v = [c.get(k) for k in ("fair_prob_b", "fair_prob_draw", "fair_prob_a")]
        if all(soccer.finite(x) and 0 <= x <= 1 for x in v) and abs(sum(v)-1) < .002:
            return [x/sum(v) for x in v]
    return None


def metric(p, h, a):
    y = 0 if h > a else 1 if h == a else 2
    return {"probability_error": .5*sum((p[k]-(j==y))**2 for j,k in enumerate(PROB)),
            "total_error": abs(p["home_score"]+p["away_score"]-h-a),
            "margin_error": abs(p["home_score"]-p["away_score"]-h+a)}


def grade(records, games, now):
    finals = {}
    for g in games:
        if g.get("sport") != "soccer": continue
        r = g.get("result") or {}
        if r.get("status") != "FT": continue
        h,a = (r.get(k) for k in SCORES)
        i = identity(g)
        if all(i) and i[-1] < now and all(type(x) is int and x >= 0 for x in (h,a)):
            finals[tuple(i)] = (h,a)
    for rec in records.values():
        if rec.get("grade") or tuple(rec["identity"]) not in finals:
            continue
        h,a = finals[tuple(rec["identity"])]
        if not rec["captured"] < rec["identity"][-1]: continue
        rec["grade"] = {"baseline": metric(rec["baseline"],h,a), "test": metric(rec["test"],h,a)}
        if rec.get("market"):
            y = 0 if h > a else 1 if h == a else 2
            rec["grade"]["market_probability_error"] = .5*sum((p-(k==y))**2 for k,p in enumerate(rec["market"]))
        rec["final"] = [h,a]


def summarize(records):
    out = {}
    avg = lambda xs: round(sum(xs)/len(xs), 5) if xs else None
    for v in VARIANTS:
        all_rows = [r for r in records.values() if r["variant"] == v]
        rows = [r for r in all_rows if r.get("grade")]
        paired = [r for r in rows if "market_probability_error" in r["grade"]]
        out[v] = {"graded": len(rows), "pending": len(all_rows)-len(rows),
                  "changed": sum(r["baseline"] != r["test"] for r in all_rows),
                  "probability_error": {k: avg([r["grade"][k]["probability_error"] for r in rows]) for k in ("baseline","test")},
                  "total_error": {k: avg([r["grade"][k]["total_error"] for r in rows]) for k in ("baseline","test")},
                  "margin_error": {k: avg([r["grade"][k]["margin_error"] for r in rows]) for k in ("baseline","test")},
                  "market_paired": {"n":len(paired), "market":avg([r["grade"]["market_probability_error"] for r in paired]),
                                    **{k:avg([r["grade"][k]["probability_error"] for r in paired]) for k in ("baseline","test")}}}
    return out


def history_provider(candidates, boot, fixtures, state, now, get):
    """Bound requests, reuse successful exact-club metrics until next completed game."""
    cache = state.setdefault("history", {})
    args = {}
    for g in candidates:
        f = av.match_fpl_lineup(g, boot, fixtures)
        if not f: continue
        near=av.stamp(g.get("start_utc"))-now<=7200
        for team in (f["team_h"], f["team_a"]):
            ids = sorted(fx["id"] for fx in fixtures if fx.get("finished") is True and
                         team in (fx.get("team_h"),fx.get("team_a")) and (av.stamp(fx.get("kickoff_time")) or now) < now)
            if not ids: continue
            players = [p for p in boot.get("elements",[]) if p.get("team")==team and
                       p.get("element_type") in (2,3,4) and (av.number(p.get("minutes")) or 0)>=(1 if near else 270)]
            affected = {p["element_type"] for p in players if p.get("status") in av.STATUS}
            for p in sorted(players,key=lambda p:(p.get("status") not in av.STATUS,-p["minutes"])):
                if not near and (p["element_type"] not in affected or p.get("status") not in (*av.STATUS,"a")): continue
                key = f"{team}:{p['id']}"; signature = ",".join(map(str,ids))
                if cache.get(key,{}).get("signature") != signature or (near and cache.get(key,{}).get("version")!=2):
                    args[key]=(p["id"],team,signature)
    # Limit each run; never mark a failed call healthy.
    def read(item):
        key,(pid,team,sig)=item
        h=av.player_history(get(f"{av.FPL}/element-summary/{pid}/"),fixtures,team,pid,now)
        return key,sig,h
    with ThreadPoolExecutor(max_workers=6) as pool:
        for key,sig,h in pool.map(read,list(args.items())[:HISTORY_BUDGET]):
            if h is not None: cache[key]={"signature":sig,"data":h,"version":2}
    def lookup(p,team,fixtures,now):
        key=f"{team}:{p['id']}"
        ids=sorted(fx["id"] for fx in fixtures if fx.get("finished") is True and team in (fx.get("team_h"),fx.get("team_a"))
                   and (av.stamp(fx.get("kickoff_time")) or now)<now)
        v=cache.get(key,{})
        return v.get("data") if v.get("signature")==",".join(map(str,ids)) else None
    return lookup


def apply_xi_pilot(g, base, xi, policy, now):
    """Recompute the complete Dixon-Coles distribution; existing market quotes stay intact."""
    factor = "soccer_confirmed_xi"
    if policy.get(factor) != pilot.FACTORS[factor]["weight"] or not xi:
        return
    if not all((xi.get(side) or {}).get("recent_starts_covered")==50 and
               soccer.finite(xi[side].get("delta")) for side in ("home","away")):
        return
    import copy
    import how
    before=copy.deepcopy(g["proj"])
    w=policy[factor]
    h,a=max(.3,base["home"]+w*xi["home"]["delta"]),max(.25,base["away"]+w*xi["away"]["delta"])
    after=projection(h,a)
    after.update(margin_home=round(after["home_score"]-after["away_score"],2),total=round(after["home_score"]+after["away_score"],2))
    if max(abs(after[k]-before[k]) for k in ("margin_home","total")) < pilot.MIN_MOVE["soccer"]:
        return
    grid=soccer.score_matrix(h,a)
    markets=copy.deepcopy(g.get("markets") or [])
    for m in markets:
        line=(m.get("consensus") or {}).get("line")
        if m["market"]=="moneyline":
            m["model"]={"line":None,"prob_a":after["away_win_prob"],"prob_draw":after["draw_prob"],
                        "prob_b":after["home_win_prob"],"proj_value":after["home_win_prob"]}
        elif m["market"]=="total" and soccer.finite(line):
            q=soccer.total_over_prob(grid,line)
            m["model"]={"line":after["total"],"prob_a":q,"prob_b":round(1-q,4),"proj_value":after["total"]}
        elif m["market"]=="spread" and soccer.finite(line):
            q=soccer.spread_home_prob(grid,line)
            m["model"]={"line":round(-after["margin_home"],2),"prob_a":round(1-q,4),"prob_b":q,"proj_value":after["margin_home"]}
    info=pilot.metadata(factor,policy,datetime.fromtimestamp(now,timezone.utc),
                         {"recent_starts_covered":100,"home_attack_delta":round(w*xi["home"]["delta"],4),
                          "away_attack_delta":round(w*xi["away"]["delta"],4)})
    bd=g.get("how")
    if bd:
        notes={**(bd.get("notes") or {}),"evidencepilot":{"text":info["source"]+"; attack only."}}
        new_how=how.finish(list(bd["pieces"])+[("evidencepilot",after["margin_home"]-before["margin_home"])],after["margin_home"],notes)
        if bd.get("total"):
            t=bd["total"]
            new_how["total"]=how.finish_total(t["start"],list(t["pieces"])+[("evidencepilot",after["total"]-before["total"])],after["total"])
        g["how"]=new_how
    g.update(proj=after,markets=markets,live_pilot={**info,"baseline":before,"forecast":after})
    g["drivers"]=[f"Confirmed XI pilot (25% of the conservative attack-only test): {g['away']['abbr']} {after['away_score']:.2f} – {g['home']['abbr']} {after['home_score']:.2f}.",
                  f"3-way win chances: {g['away']['abbr']} {after['away_win_prob']*100:.0f}% · Draw {after['draw_prob']*100:.0f}% · {g['home']['abbr']} {after['home_win_prob']*100:.0f}%."]
    g["availability_coverage"]={"status":"partial","detail":"Confirmed starting XI attack is used at limited weight. Individual defense and other injury effects are not modeled by this pilot."}
    g["context_chips"]=[c for c in g.get("context_chips",[]) if c.get("kind")!="availability"]+[{"kind":"availability","text":"Confirmed XI attack pilot"}]


def apply(dash, store, state, now, get=av.fetch, key="", pilot_policy=None):
    games = (dash.get("slate") or [])+(dash.get("recent") or [])
    records = state.setdefault("records", {})
    grade(records,games,now)
    check = datetime.fromtimestamp(now,timezone.utc).isoformat(timespec="seconds")
    candidates = sorted([g for g in dash.get("slate",[]) if eligible(g,now)],key=lambda g:g["start_utc"])
    day = date.fromisoformat(dash["meta"]["date"])
    ratings, challenger = (soccer_xg.Ratings(store,day,ridge=r) for r in (soccer_xg.RIDGE,2.))
    epl = [g for g in candidates if identity(g)[1]=="EPL"]
    boot,fixtures = (get(av.FPL+"/bootstrap-static/"),get(av.FPL+"/fixtures/")) if epl else (None,None)
    lookup = history_provider(epl,boot,fixtures,state,now,get) if isinstance(boot,dict) and isinstance(fixtures,list) else lambda *args:None
    # Lineups are useful only close to kickoff. Reuse each league's fixture list within this run.
    pitch = {}
    n_lineups=0
    prior_budget=8
    history=state.setdefault("past_lineups",{})
    for g in candidates:
        i=identity(g); code=i[1]; h,a=g["home"],g["away"]
        research = {"checked_at": check,"variants":{}}
        if code=="EPL":
            research["availability"]=av.fpl_report(g,boot,fixtures,lookup,now)
        else:
            research["availability"]={"status":"unavailable","detail":"Structured injuries and suspensions are not covered for this league."}
        if i[-1]-now <= 7200:
            lg=store["leagues"].get(code)
            lineup={"status":"unavailable","detail":"No verified lineup coverage."}
            if key and lg and n_lineups<LINEUP_BUDGET:
                if code not in pitch:
                    pitch[code]=av.pitch_list(get(f"{soccer_xg.BASE}/leagues/{lg['id']}/matches?status=upcoming",key))
                event=av.pitch_match(g,ratings,pitch[code])
                if event:
                    n_lineups+=1
                    clubs=[ratings.club(code,g[s]) for s in ("home","away")]
                    lineup=av.pitch_lineup(get(f"{soccer_xg.BASE}/matches/{event}/lineups",key),event,*clubs)
                    for side,club in zip(("home","away"),clubs):
                        if not (lineup.get(side) or {}).get("confirmed"):continue
                        old=av.previous_xi(store,code,club,day.isoformat())
                        if not old:continue
                        mid,m=old
                        if mid not in history and prior_budget>0:
                            prior_budget-=1
                            past=av.pitch_lineup(get(f"{soccer_xg.BASE}/matches/{mid}/lineups",key),mid,m[1],m[2])
                            if past.get("status")=="confirmed":history[mid]=past
                        prior=history.get(mid)
                        if prior:
                            c=av.lineup_continuity(lineup[side],prior,"home" if m[1]==club else "away",m[0])
                            if c:lineup[side]["continuity"]=c
            research["lineup"]=lineup
            if code=="EPL" and lineup.get("status")=="confirmed":
                xi=av.confirmed_xi_attack(g,lineup,boot,fixtures,lookup,now)
                if xi:research["confirmed_xi_attack"]=xi
                else:research["lineup"]["impact_detail"]="Confirmed names available, but complete exact-club player history is missing. No numerical XI test."
        else:
            research["lineup"]={"status":"not_due","detail":"Starting XIs are checked within two hours of kickoff."}
        g["soccer_research"]=research
        if research["availability"]["status"]=="checked" and not g.get("soccer_players"):
            g["availability_coverage"]={"status":"research_only","detail":"Official FPL player status checked. Live model still excludes individual availability; see soccer research."}
        if g.get("model_version")!=soccer_xg.VERSION: continue
        base=ratings.expect(code,h,a,explain=False)
        if base: base["home"],base["away"]=soccer_players.shifted(base["home"],base["away"],g.get("soccer_players"))   # the live number already counts missing regulars
        if not base or not comparable(g.get("proj") or {},projection(base["home"],base["away"])):
            research["rating_note"]="Live rating could not be reproduced; no numerical test saved."
            continue
        baseline={k:g["proj"][k] for k in PROB+SCORES}
        alt=challenger.expect(code,h,a,explain=False)
        if alt:
            research["variants"]["ridge2"]=projection(*soccer_players.shifted(alt["home"],alt["away"],g.get("soccer_players")))
        losses=research["availability"].get("attack_loss")
        if losses is not None:
            research["variants"]["fpl_attack"]=projection(max(.3,base["home"]-losses["home"]),max(.25,base["away"]-losses["away"]))
        xi=research.get("confirmed_xi_attack")
        if xi:
            research["variants"]["confirmed_xi_attack"]=projection(max(.3,base["home"]+xi["home"]["delta"]),max(.25,base["away"]+xi["away"]["delta"]))
        for v,p in research["variants"].items():
            rid=json.dumps([i,v],separators=(",",":"))
            if rid not in records:
                records[rid]={"identity":i,"variant":v,"captured":now,"baseline":baseline,"test":p,"market":market(g)}
        if xi and pilot_policy and eligible(g,now) and (g.get("soccer_players") or {}).get("lineups")!="confirmed":      # never count the same lineup twice
            try:
                apply_xi_pilot(g,base,xi,pilot_policy,now)
            except Exception as exc:
                print(f"WARNING: soccer XI pilot skipped: {type(exc).__name__}")
    if len(history)>500:
        for mid in list(history)[:-500]:history.pop(mid,None)
    dash["soccer_challenger_results"]={"version":1,"checked_at":check,"variants":summarize(records)}
    return dash


def main():
    p=argparse.ArgumentParser()
    for s in ("dashboard","xg","ledger"): p.add_argument("--"+s,type=Path,required=True)
    p.add_argument("--cards-state",type=Path)
    args=p.parse_args()
    d=json.loads(args.dashboard.read_text())
    state=json.loads(args.ledger.read_text()) if args.ledger.exists() else {"version":1}
    if state.get("version")!=1: raise ValueError("Unknown soccer research ledger version")
    apply(d,soccer_xg.load(args.xg),state,datetime.now(timezone.utc).timestamp(),key=os.getenv("PITCHAPI_API_KEY",""),pilot_policy=pilot.load_policy())
    # Soccer's independent cache freezes the last pregame forecast after kickoff.
    # Save the treatment there as well, matched by the exact snapshot id.
    if args.cards_state and args.cards_state.exists():
        cache=json.loads(args.cards_state.read_text())
        updated={g["snapshot_id"]:g for g in d.get("slate",[]) if g.get("sport")=="soccer"
                 and g.get("snapshot_id") and g.get("live_pilot") and not g.get("result")}
        cache["cards"]=[updated.get(g.get("snapshot_id"),g) for g in cache.get("cards",[])]
        soccer.write_json(args.cards_state,cache)
    soccer.write_json(args.ledger,state)
    soccer.write_json(args.dashboard,d)
    print("Soccer challenger: "+str(len(state.get("records",{})))+" saved test forecasts")


if __name__=="__main__": main()
