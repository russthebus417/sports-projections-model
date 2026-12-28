import json, requests, collections
B = "https://fvzbvcfklwkafnlwfqdz.supabase.co"; K = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK"; H = {"apikey": K, "Content-Type": "application/json"}
def go(m, p, **k): return requests.request(m, B + p, headers=H, timeout=25, **k)
def say(*a): print("PROP", *a, flush=True)
s = go("GET", "/auth/v1/settings").json(); say("auth on", [k for k, v in s["external"].items() if v is True], "signup_off", s.get("disable_signup"))
for t in ("profiles", "picks", "follows", "games", "quotes", "game_results", "reports"): r = go("GET", f"/rest/v1/{t}?select=*&limit=1"); j = r.json(); say(t, r.status_code, sorted(j[0]) if isinstance(j, list) and j else (j.get("message") if isinstance(j, dict) else "empty"))
r = go("GET", "/rest/v1/quotes?select=game_id,market,updated_at&limit=1000").json(); say("newest price", max(x["updated_at"] for x in r), "ufc totals", sum(x["market"] == "total" and x["game_id"].startswith("ufc") for x in r))
for f in ("get_profile", "moderate_user", "get_reports", "mod_list_reports", "am_i_moderator", "is_mod"): r = go("POST", f"/rest/v1/rpc/{f}", data="{}"); say(f, r.status_code, r.text[:130])
say("bucket", go("GET", "/storage/v1/object/public/avatars/x.jpg").text[:120])
r = go("GET", "/rest/v1/picks?select=units,note,custom&limit=1"); say("units col", r.status_code, r.text[:160])
r = go("POST", "/rest/v1/rpc/get_community_feed", json={"p_mode": "latest", "p_limit": 5}); say("feed", r.status_code, r.text[:300])
r = go("GET", "/rest/v1/pick_reactions?select=kind&limit=1"); say("reactions", r.status_code, r.text[:160])
for f, a in (("delete_pick", {"p_pick_id": "00000000-0000-0000-0000-000000000000"}), ("react_to_pick", {"p_pick_id": "00000000-0000-0000-0000-000000000000", "p_kind": "tail"})): r = go("POST", f"/rest/v1/rpc/{f}", json=a); say(f, r.status_code, r.text[:160])
