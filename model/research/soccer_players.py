"""Rate soccer players in every league from ESPN match lineups, and see what missing ones are worth.

Decided before looking: fitted on seasons starting 2021-23, judged on 2024-26. Player value uses only earlier matches this season. "auto" uses only how many matches in a row a regular has missed.
Bar: same sign in both halves and a smaller miss in 95% of reshuffles of the later one."""
import time, traceback, datetime as dt
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
from research.factor_lab import say, D
from research.factor_lab2 import boot
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"; B = "https://site.api.espn.com/apis/site/v2/sports/soccer/"
LG = ["eng.1", "esp.1", "ger.1", "ita.1", "fra.1", "usa.1"]
def get(u):
    for k in range(4):
        try:
            r = S.get(u, timeout=25)
            if r.status_code == 200: return r.json()
            if r.status_code == 404: return {}
        except Exception: pass
        time.sleep(1 + k)
    return {}
def fetch():
    p, q = D / "soccer_lineups2.csv.gz", D / "soccer_games2.csv.gz"
    if p.exists(): return pd.read_csv(p, dtype={"gid": str, "t": str, "p": str}), pd.read_csv(q, dtype={"gid": str, "h": str, "a": str})
    jobs = []
    for lg in LG:
        for y in range(2021, 2027):
            for m in range(12):
                a = dt.date(y + (m + 7) // 12 if lg != "usa.1" else y, (m + 7) % 12 + 1 if lg != "usa.1" else m + 1, 1); b = (a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
                if a <= dt.date(2026, 12, 28): jobs.append((lg, y, a, b))
    def month(j):
        lg, y, a, b = j; out = []
        for e in get(f"{B}{lg}/scoreboard?dates={a:%Y%m}&limit=400").get("events") or []:
            c = e["competitions"][0]
            if c["status"]["type"].get("completed"):
                t = {x["homeAway"]: x for x in c["competitors"]}; out.append((e["id"], lg, y, e["date"][:10], e["date"], t["home"]["team"]["id"], t["away"]["team"]["id"], int(t["home"].get("score") or 0), int(t["away"].get("score") or 0)))
        return out
    with ThreadPoolExecutor(8) as ex: g = pd.DataFrame([r for x in ex.map(month, jobs) for r in x], columns=["gid", "lg", "season", "day", "start", "h", "a", "hs", "as_"]).drop_duplicates("gid")
    say("matches", len(g), g.groupby("lg").size().to_dict())
    def one(r):
        out = []
        for t in get(f"{B}{r.lg}/summary?event={r.gid}").get("rosters") or []:
            for x in t.get("roster") or []:
                s = {k["name"]: k.get("value") or 0 for k in x.get("stats") or []}; ath = x.get("athlete") or {}
                if ath.get("id"): out.append((r.gid, t["team"]["id"], ath["id"], ath.get("displayName"), (x.get("position") or {}).get("abbreviation"), bool(x.get("starter")), bool(x.get("subbedIn")), s.get("totalGoals", 0), s.get("goalAssists", 0), s.get("totalShots", 0), s.get("shotsOnTarget", 0)))
        return out
    t0 = time.time()
    with ThreadPoolExecutor(16) as ex: l = pd.DataFrame([z for x in ex.map(one, g.itertuples()) for z in x], columns=["gid", "t", "p", "name", "pos", "st", "sub", "g", "ast", "sh", "sot"])
    say("lineup rows", len(l), "matches with lineups", l.gid.nunique(), round(time.time() - t0), "s"); l.to_csv(p, index=False); g.to_csv(q, index=False); return l, g
def fit(X, y): X1 = np.c_[np.ones(len(X)), X]; A = np.linalg.pinv(X1.T @ X1); b = A @ X1.T @ y; e = y - X1 @ b; return b, b / np.sqrt(np.diag(A) * (e @ e) / (len(y) - X1.shape[1]))
def main():
    l, g = fetch(); l["pos"] = l.pos.fillna(""); say("positions", l[l.st].pos.value_counts().head(30).to_dict()); GKP = {"G", "GK"}
    grp = lambda s: "G" if s in GKP else "D" if s.startswith(("CD", "LB", "RB", "D", "SW", "LWB", "RWB", "WB")) and not s.startswith("DM") else "F" if s.startswith(("F", "CF", "ST", "LF", "RF", "S", "W", "LW", "RW", "AM")) else "M"
    l["k"] = l.pos.map(grp); L = {k: [(r.p, r.k, 1. if r.st else .3, r.g + .7 * r.ast, r.sot * .3 + (r.sh - r.sot) * .04) for r in v.itertuples() if r.st or r.sub] for k, v in l.groupby(["gid", "t"])}
    T = {k: sum(x[4] for x in v) for k, v in L.items()}; rate = {}; order = defaultdict(list); men = defaultdict(dict); rows = []; auto = defaultdict(lambda: [0, 0]); base = {lg: 1.4 for lg in LG}
    for day, q in g.sort_values("start").groupby("day", sort=True):
        for r in q.itertuples():
            o = lambda t: rate.setdefault(t, [0., 0.]); ph, pa = base[r.lg] + .17 + o(r.h)[0] + o(r.a)[1], base[r.lg] - .17 + o(r.a)[0] + o(r.h)[1]; F = {}
            for s, t in (("h", r.h), ("a", r.a)):
                key = (r.season, t); n = len(order[key]); now = L.get((r.gid, t))
                if n < 6 or not now or sum(x[2] == 1 for x in now) < 11: continue
                here = {x[0]: x[2] for x in now}; f = defaultdict(float)
                for p, (w, k, gi, xg, last, st) in men[key].items():
                    part = w / n
                    if part < .35: continue
                    away = n - 1 - last; miss = 1 - here.get(p, 0.) if here.get(p, 0.) < 1 else 0.; inv = (gi + xg + 5 * {"F": .55, "M": .3, "D": .13, "G": 0.}[k]) / (w + 5); over = max(0., inv - .2)
                    x = part * miss; f["n"] += x; f["n" + k] += x; f["att"] += x * over; auto[min(away, 5)][0] += here.get(p, 0.) == 0; auto[min(away, 5)][1] += 1
                    c = (.13, .5, .65, .75, .8, .9)[min(away, 5)] if away else 0.; f["an"] += c * part; f["aatt"] += c * part * over; f["anG"] += c * part * (k == "G")
                F[s] = f
            if len(F) == 2:
                z = dict(gid=r.gid, season=r.season, day=r.day, lg=r.lg, e=np.clip(r.hs - r.as_, -4, 4) - (ph - pa), et=r.hs + r.as_ - ph - pa, x=(T.get((r.gid, r.h), 0) - T.get((r.gid, r.a), 0)) - (ph - pa))
                for c in ("n", "nF", "nM", "nD", "nG", "att", "an", "aatt", "anG"): z[c] = F["a"][c] - F["h"][c]; z["s" + c] = F["a"][c] + F["h"][c]
                rows.append(z)
            xh, xa = T.get((r.gid, r.h)), T.get((r.gid, r.a)); gh = .4 * r.hs + .6 * xh if xh else r.hs; ga = .4 * r.as_ + .6 * xa if xa else r.as_
            for t, u, pred, real in ((r.h, r.a, ph, gh), (r.a, r.h, pa, ga)): d = .05 * (real - pred); o(t)[0] += d; o(u)[1] += d
            base[r.lg] += .003 * ((gh + ga) / 2 - base[r.lg])
        for r in q.itertuples():
            for t in (r.h, r.a):
                now = L.get((r.gid, t)); key = (r.season, t)
                if not now: continue
                n = len(order[key]); order[key].append(r.gid)
                for p, k, w, gi, xg in now: v = men[key].get(p, (0., k, 0., 0., 0, 0)); men[key][p] = (v[0] + w, k if v[5] == 0 or w == 1 else v[1], v[2] + gi, v[3] + xg, n, v[5] + (w == 1))
    say("sat again after missing k", {k: (round(a / b, 2), b) for k, (a, b) in sorted(auto.items())}); z = pd.DataFrame(rows); o, n = z[z.season <= 2023], z[z.season >= 2024]; say("games", len(o), len(n), "miss", round(z.e.abs().mean(), 3), "avg regulars out", round(z.sn.mean() / 2, 2), "att", round(z.satt.mean() / 2, 3), "auto att", round(z.saatt.mean() / 2, 3))
    for y, p in (("e", ""), ("x", ""), ("et", "s")):
        for c in (["n"], ["att"], ["n", "att"], ["nF", "nM", "nD", "nG"], ["aatt"], ["an"], ["an", "aatt"], ["anG"]):
            X = [p + k for k in c]; b, t = fit(o[X].values, o[y].values); b2, t2 = fit(n[X].values, n[y].values); ba = fit(z[X].values, z[y].values)[0]; g0 = n[y].values - n[y].mean(); v = (n[X].values - n[X].values.mean(0)) @ b[1:]; gain = g0 ** 2 - (g0 - v) ** 2; lo, hi = boot(gain, n.day.values)
            say(f"{ {'e': 'margin', 'x': 'chances', 'et': 'total'}[y]:7s} {'+'.join(c):12s} old {np.round(b[1:], 2)} (t {np.round(t[1:], 1)}) new {np.round(b2[1:], 2)} (t {np.round(t2[1:], 1)}) all {np.round(ba[1:], 2)} | later gain {gain.mean():+.4f} (90% {lo:+.4f} to {hi:+.4f}) by season {pd.Series(gain).groupby(n.season.values).mean().round(3).to_dict()}")
    for lab, v in ((".05 a regular expected out", lambda q: .05 * q.an), (".04 + .10 attack", lambda q: .04 * q.an + .10 * q.aatt), (".03 + .12 attack", lambda q: .03 * q.an + .12 * q.aatt), ("lineup known: .08", lambda q: .08 * q.n), ("lineup known: .07 + .05 attack", lambda q: .07 * q.n + .05 * q["att"]), ("lineup known: .06 + .08 attack", lambda q: .06 * q.n + .08 * q["att"])):
        for y in ("e", "x"):
            r = [];
            for q in (o, n): y0 = q[y].values - q[y].mean(); gain = y0 ** 2 - (y0 - v(q).values) ** 2; lo, hi = boot(gain, q.day.values); r.append(f"{gain.mean():+.4f} ({lo:+.4f} to {hi:+.4f})")
            say("PICK", lab, {"e": "goals", "x": "chances"}[y], "old", r[0], "new", r[1], "size", round(float(v(z).abs().mean()), 3), "max", round(float(v(z).abs().max()), 2))
    say("by league", {k: np.round(fit(q[["n"]].values, q.e.values)[0][1], 3) for k, q in z.groupby("lg")})


if __name__ == "__main__":
    try: main()
    except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
