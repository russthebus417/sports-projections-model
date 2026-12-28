import base64, hashlib, io, json, requests, tarfile
def say(*a): print("PROP", *a, flush=True)
sri = lambda b: "sha384-" + base64.b64encode(hashlib.sha384(b).digest()).decode()
m = requests.get("https://registry.npmjs.org/@supabase/supabase-js/2.49.4", timeout=25).json(); t = requests.get(m["dist"]["tarball"], timeout=40).content
say("package intact", m["dist"]["integrity"] == "sha512-" + base64.b64encode(hashlib.sha512(t).digest()).decode())
f = {x.name: tarfile.open(fileobj=io.BytesIO(t)).extractfile(x.name).read() for x in tarfile.open(fileobj=io.BytesIO(t)) if "/umd/" in x.name and x.name.endswith(".js")}; say({k: (len(v), sri(v)) for k, v in f.items()})
for u in ("supabase.js", "supabase.min.js"): r = requests.get("https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.49.4/dist/umd/" + u, timeout=25); say(u, r.status_code, len(r.content), sri(r.content), r.headers.get("access-control-allow-origin"), r.text[:90].replace("\n", " "))
r = requests.get("https://fvzbvcfklwkafnlwfqdz.supabase.co/auth/v1/authorize?provider=google&redirect_to=https://evil.example/", allow_redirects=False, timeout=25); from urllib.parse import urlparse, parse_qs
q = parse_qs(urlparse(r.headers.get("location", "")).query); s = q.get("state", [""])[0]
try: x = json.loads(base64.urlsafe_b64decode(s.split(".")[1] + "==")); say("sign-in return address", {k: x.get(k) for k in ("site_url", "referrer")})
except Exception as e: say("state is private", r.status_code, urlparse(r.headers.get("location", "")).netloc, q.get("scope"))
