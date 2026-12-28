import requests
B = "https://fvzbvcfklwkafnlwfqdz.supabase.co"; K = "sb_publishable_WZO1jGY6pzk2EHVQwxs-fQ_BaZzk2aK"; H = {"apikey": K, "Content-Type": "application/json"}
def go(m, p, **k): return requests.request(m, B + p, headers=H, timeout=25, **k)
def say(*a): print("PROP", *a, flush=True)
s = go("GET", "/auth/v1/settings").json(); say("auth on", [k for k, v in s["external"].items() if v is True])
r = go("POST", "/rest/v1/rpc/get_profile", json={"p_username": "Russ_The_Bus"}); say("get_profile", r.status_code, r.text[:200])
r = go("GET", "/rest/v1/profiles?select=avatar_version&limit=1"); say("avatar col", r.status_code, r.text[:160])
r = go("GET", "/rest/v1/picks?select=rx_side&limit=1"); say("rx col", r.status_code, r.text[:160])
r = go("GET", "/storage/v1/object/public/avatars/x.jpg"); say("bucket", r.status_code, r.text[:160])
