"""Outside check of the community database with the public key only. Reads, and writes that can't create anything (made-up ids that no row has)."""
import base64, hashlib, json, re, requests
B = "https://fvzbvcfklwkafnlwfqdz.supabase.co"; K = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK"; H = {"apikey": K, "Content-Type": "application/json"}; N = "00000000-0000-0000-0000-000000000000"
def go(m, p, **k):
    r = requests.request(m, B + p, headers={**H, **k.pop("h", {})}, timeout=25, **k); return r
def say(*a): print("PROP", *a, flush=True)
s = go("GET", "/auth/v1/settings").json(); say("auth", {"signup_off": s.get("disable_signup"), "autoconfirm": s.get("mailer_autoconfirm"), "on": [k for k, v in (s.get("external") or {}).items() if v is True]})
for t in ("profiles", "games", "quotes", "game_results", "picks", "follows", "reports", "moderators", "sync_runs", "users"):
    r = go("GET", f"/rest/v1/{t}?select=*&limit=1", h={"Prefer": "count=exact"}); j = r.json(); say("read", t, r.status_code, r.headers.get("content-range"), sorted(j[0]) if isinstance(j, list) and j else (j if isinstance(j, dict) else "empty"))
for sch in ("private", "auth", "extensions", "cron"): r = go("GET", "/rest/v1/moderators?limit=1", h={"Accept-Profile": sch}); say("schema", sch, r.status_code, r.text[:110])
for t, body in (("picks", {"user_id": N, "game_id": "x", "sport": "nba", "market": "total", "side": "over", "price": 100, "book": "x"}), ("profiles", {"user_id": N, "username": "zz_probe"}), ("follows", {"follower_id": N, "followed_id": N}), ("quotes", {"game_id": "none:0", "market": "total", "side": "over", "price": 100, "book": "x"}), ("game_results", {"game_id": "none:0"}), ("reports", {"reporter_id": N, "target_type": "pick", "target_id": N, "reason": "spam"})):
    r = go("POST", f"/rest/v1/{t}", data=json.dumps(body)); key = {"picks": "id", "profiles": "user_id", "follows": "follower_id", "reports": "id"}.get(t); say("insert", t, r.status_code, r.json().get("message") if r.text else ""); f = f"{key}=eq.{N}" if key else "game_id=eq.none:0"
    c = {"picks": {"status": "won"}, "profiles": {"is_banned": True}, "follows": {"created_at": "2026-01-01"}, "quotes": {"price": 100}, "game_results": {"home_score": 1}, "reports": {"status": "open"}}[t]
    r = go("PATCH", f"/rest/v1/{t}?{f}", data=json.dumps(c)); say("update", t, r.status_code, r.json().get("message") if r.text else "ALLOWED(no rows)"); r = go("DELETE", f"/rest/v1/{t}?{f}"); say("delete", t, r.status_code, r.json().get("message") if r.text else "ALLOWED(no rows)")
for f, a in (("post_pick", {"p_game_id": "none:0", "p_market": "total", "p_side": "over", "p_displayed_price": 100}), ("set_username", {"p_username": "zz_probe"}), ("delete_my_account", {}), ("moderate_user", {"p_target_user_id": N, "p_action": "ban"}), ("get_leaderboard", {}), ("get_community_feed", {}), ("is_moderator", {"p_uid": N}), ("http_get", {"uri": "https://example.com"}), ("sync_russdex_from_github", {})):
    r = go("POST", f"/rest/v1/rpc/{f}", data=json.dumps(a)); say("call", f, r.status_code, r.text[:150])
r = go("GET", "/rest/v1/"); say("api description", r.status_code, sorted((r.json().get("paths") or {})) if r.status_code == 200 else r.text[:100])
q = go("GET", "/rest/v1/quotes?select=market,is_stale,updated_at,game_id&limit=1000").json(); import collections; say("quotes", dict(collections.Counter((x["game_id"].split(":")[0], x["market"], x["is_stale"]) for x in q)), "newest", max(x["updated_at"] for x in q))
say("game statuses", dict(collections.Counter(x["status"] for x in go("GET", "/rest/v1/games?select=status&limit=1000").json()))); say("started but still scheduled", go("GET", "/rest/v1/games?select=game_id,start_utc,status&status=eq.scheduled&start_utc=lt.now()").json()[:5])
v = requests.get("https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.49.4/dist/umd/supabase.min.js", timeout=25); say("sdk", v.status_code, len(v.content), "sha384-" + base64.b64encode(hashlib.sha384(v.content).digest()).decode())
