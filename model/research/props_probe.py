"""Which free sources publish player prop odds, from how many books?"""
import json, datetime as dt
import requests
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
def get(u, **p):
    try:
        r = S.get(u, params=p, timeout=25)
        try: return r.status_code, r.json()
        except ValueError: return r.status_code, r.text[:150]
    except Exception as e: return 0, repr(e)[:150]
def shape(x, d=0):
    if isinstance(x, dict): return {k: shape(v, d + 1) if d < 3 else type(v).__name__ for k, v in list(x.items())[:14]}
    if isinstance(x, list): return [len(x), shape(x[0], d + 1) if x else None]
    return str(x)[:50]
day = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)
for lg, esp in (("nba", "basketball/leagues/nba"), ("nfl", "football/leagues/nfl")):
    c, j = get(f"https://api.actionnetwork.com/web/v2/scoreboard/{lg}", date=day.strftime("%Y%m%d"), periods="event")
    gs = (j.get("games") or []) if isinstance(j, dict) else []
    print("AN", lg, c, [(g["id"], g.get("status"), g.get("num_bets")) for g in gs][:8])
    for g in [g for g in gs if g.get("status") == "scheduled"][:1] or gs[:1]:
        for u in (f"https://api.actionnetwork.com/web/v2/games/{g['id']}/props", f"https://api.actionnetwork.com/web/v1/games/{g['id']}/props", f"https://api.actionnetwork.com/web/v2/scoreboard/{lg}/markets?customPickTypes=core_bet_type_27_points"):
            c, p = get(u); print("ANPROP", lg, u.split("/web/")[1][:70], c, json.dumps(shape(p))[:1500])
    c, j = get(f"https://site.api.espn.com/apis/site/v2/sports/{esp.replace('/leagues','')}/scoreboard", dates=day.strftime("%Y%m%d"))
    ev = [e for e in (j.get("events") or []) if e["status"]["type"]["state"] == "pre"] if isinstance(j, dict) else []
    for e in ev[:1]:
        b = f"https://sports.core.api.espn.com/v2/sports/{esp}/events/{e['id']}/competitions/{e['id']}/odds"
        c, o = get(b); items = o.get("items", []) if isinstance(o, dict) else []; print("ESPN", lg, c, [(i.get("provider") or {}).get("name") for i in items], [(i.get("provider") or {}).get("id") for i in items])
        for i in items[:3]:
            pid = (i.get("provider") or {}).get("id"); c, p = get(f"{b}/{pid}/propBets", limit=1000)
            print("ESPNPROP", lg, pid, c, json.dumps(shape(p))[:900])
            if isinstance(p, dict) and p.get("items"):
                from collections import Counter
                print("ESPNTYPES", p.get("count"), Counter((x.get("type") or {}).get("name") for x in p["items"]).most_common(25)); print("ESPNITEM", json.dumps(p["items"][0])[:900])
