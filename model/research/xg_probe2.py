"""Why does the soccer chance feed answer 500 for five leagues? Prints statuses and short bodies only."""
import json, os, time, requests
from datetime import date, timedelta
K = os.environ["PITCHAPI_API_KEY"]; B = "https://api.pitchapi.dev/v1"; S = json.load(open("models/soccer_xg_seed.json"))["leagues"]
def go(path, **q):
    t = time.time()
    try: r = requests.get(B + path, params=q, headers={"X-API-KEY": K}, timeout=25)
    except Exception as e: return type(e).__name__, 0, ""
    try: d = r.json().get("data"); m = d if isinstance(d, list) else (d or {}).get("matches") or []; info = f"{len(m)} matches, newest finished {max([x['time_utc'][:10] for x in m if x.get('status') == 'finished'] or ['-'])}"
    except Exception: info = ""
    return r.status_code, round(time.time() - t, 1), info if r.status_code == 200 else r.text[:220].replace(K, "***")
for c, l in S.items():
    print("PROP", c, l["id"], "seed newest", max(m[0] for m in l["matches"].values()), "| plain", go(f"/leagues/{l['id']}/matches"))
    if c != "EPL":
        print("PROP   league", go(f"/leagues/{l['id']}")); a, b = str(date.today() - timedelta(days=21)), str(date.today())
        for q in ({"status": "finished"}, {"limit": 20}, {"page": 1, "limit": 20}, {"from": a, "to": b}, {"date_from": a, "date_to": b}, {"season": "2026/2027"}): print("PROP  ", q, go(f"/leagues/{l['id']}/matches", **q)); time.sleep(.4)
r = requests.get(B + "/leagues", headers={"X-API-KEY": K}, timeout=25); print("PROP leagues", r.status_code, {k: v for k, v in r.headers.items() if "limit" in k.lower() or "quota" in k.lower()})
d = r.json().get("data"); d = d if isinstance(d, list) else (d or {}).get("leagues") or []; ids = {l["id"] for l in S.values()}; print("PROP same ids", [(x.get("id"), x.get("name")) for x in d if x.get("id") in ids]); print("PROP by name", [(x.get("id"), x.get("name"), str(x.get("country"))[:20]) for x in d if any(n in str(x.get("name")).lower() for n in ("laliga", "la liga", "serie a", "bundesliga", "ligue 1", "mls", "major league soccer", "premier league"))][:25])
