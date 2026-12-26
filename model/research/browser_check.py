import re, time
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome"); c = b.new_page(viewport={"width": 390, "height": 844}); err, req = [], []
    c.on("pageerror", lambda e: err.append(str(e)[:200])); c.on("console", lambda m: m.type == "error" and err.append(m.text[:200]))
    c.on("response", lambda r: re.search("espn|actionnetwork", r.url) and req.append((r.status, r.url.split("?")[0][-45:])))
    sizes = []; c.on("requestfinished", lambda r: re.search("espn|actionnetwork", r.url) and sizes.append(r.sizes()["responseBodySize"]))
    c.goto("https://russthebus417.github.io/sports-projections-model/"); c.wait_for_timeout(12000)
    st = lambda: c.inner_text("#updated")
    print("PROP version", re.findall(r"app\.js\?v=[\w-]+", c.content()), "|", st(), "| feeds", len(req), {s for s, _ in req}, "bytes", sum(sizes), "| errors", err[:4])
    print("PROP headings", [x.strip() for x in c.locator("h2").all_inner_texts()], "notice:", c.inner_text("#snapshotNotice")[:200])
    print("PROP lead", c.locator(".lead").all_inner_texts(), "font", c.evaluate("document.fonts.check('16px Archivo')"), "width", c.evaluate("document.documentElement.scrollWidth"))
    for k in c.locator(".slip").all()[:4]: print("PROP slip", k.inner_text().replace("\n", " | "))
    for k in (c.locator(".row.live").all() + c.locator(".row").all())[:4]: print("PROP row", k.inner_text().replace("\n", " | ")[:200])
    for v in ["props", "results", "stats", "slate"]:
        c.click(f"[data-view={v}]"); c.wait_for_timeout(300); print("PROP page", v, c.locator("h1, h2").all_inner_texts()[:8])
    c.wait_for_timeout(6000); n = len(req); t = time.time(); c.click("#refreshBtn"); c.wait_for_function("document.querySelector('#refreshBtn').textContent==='Refresh'", timeout=60000)
    print("PROP refresh secs", round(time.time() - t, 1), "new requests", len(req) - n, "|", st(), "| errors", err[:4])
