"""When a line moves a long way and our number stays near the old one, should we follow, and how far?

"Behind" is the site's rule: the line moved at least T, and our number still sits more than half that move away, on the opening side.
Fix tested: ours + k * (line - ours), only in those games. k comes from the earlier seasons, the score from the later ones.
Passes for a sport and market when, on the later games: average miss gets smaller, the 90% range of the gain is above zero,
and k is at least 0.1. Also shown: the same k for games that are not behind, to see if a big move really means more.
"""
import json, sys, traceback
import numpy as np, pandas as pd
from research import early_lines as E

T = {"nfl": (4, 5), "nba": (5, 7), "ncaaf": (5, 6), "ncaab": (5, 7)}
rng = np.random.default_rng(5)


def k_of(d):
    x, y = d.close - d.ours, d.result - d.ours
    return float((x * y).sum() / max((x * x).sum(), 1e-9))


def kci(d):
    if len(d) < 15: return None
    i = rng.integers(0, len(d), (1500, len(d))); x, y = (d.close - d.ours).values, (d.result - d.ours).values
    return [round(float(v), 2) for v in np.percentile((x[i] * y[i]).sum(1) / (x[i] ** 2).sum(1), [5, 95])]


def behind(d, t):
    m = d.close - d.open
    return (m.abs() >= t) & ((d.close - d.ours) * np.sign(m) > m.abs() / 2)


def score(tag, d, cut, t):
    d = d.dropna(subset=["ours", "open", "close", "result"])
    for frac in (1, .6):
        th = max(1.5, round(2 * t * frac) / 2); b = behind(d, th); e, l = d[b & (d.date < cut)], d[b & (d.date >= cut)]; r = d[~b]
        o = dict(move=th, n_early=len(e), n_late=len(l), share=round(float(b.mean()), 3), k_early=round(k_of(e), 2) if len(e) else None, k_early_ci=kci(e), k_late=round(k_of(l), 2) if len(l) else None, k_all=round(k_of(d[b]), 2), k_all_ci=kci(d[b]), k_other_games=round(k_of(r), 2), k_other_ci=kci(r))
        for name, s in (("early", e), ("late", l)):
            if len(s): o["miss_" + name] = dict(ours=round(float((s.result - s.ours).abs().mean()), 2), line=round(float((s.result - s.close).abs().mean()), 2), open=round(float((s.result - s.open).abs().mean()), 2))
        if len(e) >= 25 and len(l) >= 15:
            for nm, k in (("k_early", min(1, max(0, k_of(e)))), ("half", .5), ("three_quarters", .75)):
                g = ((l.result - l.ours).abs() - (l.result - l.ours - k * (l.close - l.ours)).abs()).values; w = ((l.result - l.ours) ** 2 - (l.result - l.ours - k * (l.close - l.ours)) ** 2).values
                bs = g[rng.integers(0, len(g), (3000, len(g)))].mean(1); o["gain_" + nm] = dict(k=round(k, 2), points=round(float(g.mean()), 2), ci=[round(float(v), 2) for v in np.percentile(bs, [5, 95])], sq=round(float(w.mean()), 1))
        print("PROP", tag, json.dumps(o), flush=True)


def pro(sport):
    got = {}; E.report = lambda rows, cut: got.setdefault(len(got), rows) and {}
    order = []; real = E.pair
    E.pair = lambda *a: order.append(1) or real(*a)
    E.study(sport)
    for rows in got.values():
        if rows[0]["kind"] == "ml": continue
        d = pd.DataFrame(rows); mk = "total" if d.open.mean() > 20 else "spread"
        print("PROP", sport, mk, "games", len(d), d.date.min(), d.date.max(), flush=True)
        score(f"{sport} {mk}", d, E.TEST_START[sport], T[sport][mk == "total"])


def college():
    from research import college_study as C
    C.main()
    for sport, cut in (("ncaaf", "2026-07-01"), ("ncaab", "2026-07-01")):
        try:
            j = pd.read_csv(f"research/data/college_{sport}.csv", low_memory=False); j["date"] = pd.to_datetime(j.start, utc=True).dt.strftime("%Y-%m-%d")
            c = cut if sport == "ncaaf" else "2025-11-01"
            for mk, a in (("spread", ("pm", "om", "cm", "y")), ("total", ("pt", "ot", "ct", "tot"))):
                d = pd.DataFrame({"date": j.date, "ours": j[a[0]], "open": j[a[1]], "close": j[a[2]], "result": j[a[3]]})
                d = d[(d.close - d.open).abs() <= 25]; print("PROP", sport, mk, "games", len(d.dropna()), flush=True); score(f"{sport} {mk}", d, c, T[sport][mk == "total"])
        except Exception: print("PROP", sport, "ERROR", traceback.format_exc()[-800:].replace("\n", " / "), flush=True)


def nfl():
    """Our past NFL numbers with the median opening and closing line across books (weekly pages, so every game is there)."""
    from research import college_study as C; from data import multibook_free as M; import config
    cap = {}; keep = E.R._run_challengers_for_sport; E.R._run_challengers_for_sport = lambda s, rows, **k: cap.__setitem__(s, rows) or {}
    E.R.run_nfl_v25(); E.R._run_challengers_for_sport = keep
    df = E.H.load_multiseason_nfl(); hc, ac = ("abbr_home", "abbr_away") if "abbr_home" in df else ("home_abbr", "away_abbr")
    gid = next(c for c in ("game_id", "GAME_ID", "id") if c in df); who = {str(x[0]): (str(x[1]), str(x[2])) for x in df[[gid, ac, hc]].itertuples(index=False)}
    out = []
    from concurrent.futures import ThreadPoolExecutor
    def one(u):
        j = C.get(u); return M.parse_games({**j, "_captured_utc": "2026-01-01T00:00:00+00:00"}, sport="nfl") if j else []
    with ThreadPoolExecutor(6) as p:
        for r in p.map(one, [f"{M.BASE}/nfl?bookIds={M.REQUEST_IDS}&period=game&season={y}&seasonType={t}&week={k}" for y in (2023, 2024, 2025, 2026) for t, W in (("reg", range(1, 19)), ("post", range(1, 6))) for k in W]): out += r
    print("PROP nfl pages", len(out), {k: v for k, v in (out[0] if out else {}).items() if k != "lines"}, list(who.values())[:2], flush=True)
    last = lambda n: str(n or "").lower().split()[-1]
    names = {"ARI":"cardinals","ATL":"falcons","BAL":"ravens","BUF":"bills","CAR":"panthers","CHI":"bears","CIN":"bengals","CLE":"browns","DAL":"cowboys","DEN":"broncos","DET":"lions","GB":"packers","HOU":"texans","IND":"colts","JAX":"jaguars","JAC":"jaguars","KC":"chiefs","LA":"rams","LAR":"rams","LAC":"chargers","LV":"raiders","LVR":"raiders","MIA":"dolphins","MIN":"vikings","NE":"patriots","NO":"saints","NYG":"giants","NYJ":"jets","PHI":"eagles","PIT":"steelers","SEA":"seahawks","SF":"49ers","TB":"buccaneers","TEN":"titans","WAS":"commanders","WSH":"commanders"}
    by = {}
    for g in out:
        f = lambda k: [getattr(l, k) for l in g["lines"] if getattr(l, k) is not None]; md = lambda k: float(np.median(f(k))) if f(k) else np.nan
        by.setdefault((last(g["away_team"]), last(g["home_team"])), []).append((pd.Timestamp(g["commence_time"]), md("spread_home"), md("total"), md("open_spread_home"), md("open_total")))
    rows = {"spread": [], "total": []}; hit = 0; all_ = [r for r in cap["nfl"] if r["date"] >= "2023-09-01" and r["date"] < E.NFL_FORWARD]
    for r in all_:
        a, h = who.get(str(r["game_id"]), ("", "")); c = [x for x in by.get((names.get(a), names.get(h)), []) if abs((x[0].tz_convert(None) - pd.Timestamp(r["date"])).total_seconds()) < 2 * 86400]
        if not c: continue
        hit += 1; _, cs, ct, os_, ot = c[0]
        rows["spread"].append(dict(date=r["date"], ours=r["bm"], open=-os_, close=-cs, result=r["act_margin"])); rows["total"].append(dict(date=r["date"], ours=r["bt"], open=ot, close=ct, result=r["act_total"]))
    print("PROP nfl matched", hit, "of", len(all_), flush=True)
    for mk in rows:
        d = pd.DataFrame(rows[mk]); print("PROP nfl", mk, "with both lines", len(d.dropna()), flush=True)
        for cut in ("2025-09-01", E.TEST_START["nfl"]): score(f"nfl {mk} later from {cut}", d, cut, T["nfl"][mk == "total"])


if __name__ == "__main__":
    for f, a in ((nfl, ()),):
        try: f(*a)
        except Exception: print("PROP ERROR", a, traceback.format_exc()[-1000:].replace("\n", " / "), flush=True)
