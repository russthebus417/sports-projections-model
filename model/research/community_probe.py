import base64, gzip, io, requests, tarfile
t = tarfile.open(fileobj=io.BytesIO(requests.get("https://registry.npmjs.org/@supabase/supabase-js/-/supabase-js-2.49.4.tgz", timeout=40).content))
for n in ("package/dist/umd/supabase.js", "package/LICENSE"):
    try: s = base64.b64encode(gzip.compress(t.extractfile(n).read(), 9)).decode()
    except KeyError: print("FILE", n, "missing"); continue
    for i in range(0, len(s), 4000): print("FILE", n, i // 4000, s[i:i + 4000], flush=True)
