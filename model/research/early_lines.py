"""Early-line test: does our number predict where the line moves, and does it beat the opening line?

Per sport and market, with v = home margin, total, or logit(home win chance):
  gap = ours - open, move = close - open, miss = result - open.
  move_slope: how far the line moves toward us per unit of gap. The quickest sign of an edge.
  result_slope: how much of the gap turned out right against the opening line. 0 = our number adds nothing.
  bets: take our side at the opening price when the gap is in the top third (cutoff from the earlier period only).
Everything is split into an earlier and a later period. NFL 2026 weeks 16+ stay unscored.
"""
from __future__ import annotations
import json, sys, traceback
import numpy as np
from backtest import runner_v25 as R
from backtest import historical_data as H

TEST_START = {"nba": "2026-03-16", "nhl": "2026-03-16", "mlb": "2026-08-16", "nfl": "2026-09-01"}
NFL_FORWARD = "2026-12-15"
SD = {"nba": (13.5, 19.0), "nfl": (13.2, 13.4)}
logit = lambda p: float(np.log(p / (1 - p)))
dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)


def boot(f, dates, n=2000):
    """90% interval, resampling whole days. f takes row indices."""
    rng = np.random.default_rng(7); u, inv = np.unique(dates, return_inverse=True)
    by = [np.flatnonzero(inv == i) for i in range(len(u))]
    return [round(float(q), 4) for q in np.quantile([f(np.concatenate([by[j] for j in rng.integers(0, len(u), len(u))])) for _ in range(n)], [.05, .95])]


def slope(x, y):
    return float((x * y).sum() / max((x * x).sum(), 1e-9))


def report(rows, cut):
    """rows: date, ours, open, close, result, price_h, price_a (opening odds), kind."""
    out = {}
    early = [r for r in rows if r["date"] < cut]; late = [r for r in rows if r["date"] >= cut]
    if len(early) < 60 or len(late) < 40:
        return {"n_early": len(early), "n_late": len(late)}
    top = float(np.quantile([abs(r["ours"] - r["open"]) for r in early], 2 / 3))
    for name, rs in (("early", early), ("late", late)):
        a = {k: np.array([r[k] for r in rs], float) for k in ("ours", "open", "close")}; d = np.array([r["date"] for r in rs])
        g, m = a["ours"] - a["open"], a["close"] - a["open"]
        o = {"n": len(rs), "same_as_open": round(float((m == 0).mean()), 3), "avg_move": round(float(np.abs(m).mean()), 3), "avg_gap": round(float(np.abs(g).mean()), 3),
             "move_slope": round(slope(g, m), 4), "move_ci": boot(lambda i: slope(g[i], m[i]), d)}
        moved = (m != 0) & (np.abs(g) >= top)
        o["moved_our_way"] = [round(float((g[moved] * m[moved] > 0).mean()), 3), int(moved.sum())] if moved.any() else None
        res = np.array([r["result"] for r in rs], float)
        if rs[0]["kind"] == "ml":
            ex = lambda v: 1 / (1 + np.exp(-v)); L = lambda v: float(-(res * np.log(ex(v)) + (1 - res) * np.log(1 - ex(v))).mean())
            o["logloss"] = {k: round(L(a[k]), 5) for k in a}
            won = np.where(g > 0, res == 1, res == 0); push = np.zeros(len(rs), bool)
        else:
            z = res - a["open"]
            o["avg_miss"] = {k: round(float(np.abs(res - a[k]).mean()), 3) for k in a}
            o["result_slope"] = round(slope(g, z), 4); o["result_ci"] = boot(lambda i: slope(g[i], z[i]), d)
            zc, gc = res - a["close"], a["ours"] - a["close"]
            o["result_slope_close"] = round(slope(gc, zc), 4); o["result_close_ci"] = boot(lambda i: slope(gc[i], zc[i]), d)
            won, push = z * g > 0, z == 0
        price = np.array([r["price_h"] if x > 0 else r["price_a"] for r, x in zip(rs, g)], float)
        pay = np.where(push, 0, np.where(won, np.array([dec(p) for p in price]) - 1, -1.0)); b = np.abs(g) >= top
        if b.any():
            P, D = pay[b], d[b]
            o["bets"] = {"cutoff": round(top, 3), "n": int(b.sum()), "win": round(float((P > 0).sum() / max((P != 0).sum(), 1)), 3), "roi": round(float(P.mean()), 4), "roi_ci": boot(lambda i: P[i].mean(), D),
                         "line_gain": round(float((np.sign(g) * m)[b].mean()), 4)}
        out[name] = o
    return out


def openers(sport, dates):
    """Action Network's opening line (book 30) with the closing line, from the cached scoreboards."""
    H.fetch_action_network_dates(sport, sorted(dates)); out = {}
    for d in dates:
        f = H.HIST_CACHE_DIR / f"an_{sport}_{d.replace('-', '')}.json"
        if not f.exists(): continue
        for g in json.loads(f.read_text()).get("games") or []:
            c = H.clean_action_network_game(g, sport); mk = (g.get("markets") or {}).get("30")
            o = H.clean_action_network_game({**g, "markets": {"68": mk}}, sport) if mk else None
            if c and o: out.setdefault((d, c["away_abbr"], c["home_abbr"]), []).append((o, c))
    return {k: v[0] for k, v in out.items() if len(v) == 1}


def fair(o, a, b):
    if not o.get(a) or not o.get(b): return None
    x, y = 1 / dec(o[a]), 1 / dec(o[b])
    return x / (x + y) if 1.0 <= x + y <= 1.12 else None


def pair(sport, r, o, c):
    """One game's rows for each market, or nothing where the opening line looks broken."""
    out = {}; lim = {"nba": 12, "nfl": 10, "nhl": 1.5, "mlb": 2.5}[sport]
    if sport in ("nba", "nfl") and o.get("spread_home") is not None and c.get("spread_home") is not None and abs(o["spread_home"] - c["spread_home"]) <= lim:
        out["spread"] = dict(kind="pts", ours=r["bm"], open=-o["spread_home"], close=-c["spread_home"], result=r["act_margin"], price_h=o.get("spread_home_odds") or -110, price_a=o.get("spread_away_odds") or -110)
    if o.get("total") and c.get("total") and abs(o["total"] - c["total"]) <= lim:
        out["total"] = dict(kind="pts", ours=r["bt"], open=o["total"], close=c["total"], result=r["act_total"], price_h=o.get("over_odds") or -110, price_a=o.get("under_odds") or -110)
    p, q = fair(o, "ml_home", "ml_away"), fair(c, "ml_home", "ml_away")
    if p and q and abs(p - q) < .25 and r["act_margin"]:
        out["ml"] = dict(kind="ml", ours=logit(min(max(r["p_ml"], .02), .98)), open=logit(p), close=logit(q), result=float(r["act_margin"] > 0), price_h=o["ml_home"], price_a=o["ml_away"])
    return {k: {**v, "date": r["date"]} for k, v in out.items()}


def study(sport):
    cap = {}; keep = R._run_challengers_for_sport
    R._run_challengers_for_sport = lambda s, rows, **k: cap.__setitem__(s, rows) or {}
    if sport == "nba":   # injury reports come after the line opens, so they would be a look ahead
        real = R._run_nba_pass
        def no_inj(df, odds, **k):
            if df["game_date"].astype(str).max() > "2026-03-16": k["use_injuries"] = False
            return real(df, odds, **k)
        R._run_nba_pass = no_inj
    getattr(R, f"run_{sport}_v25")(); R._run_challengers_for_sport = keep
    df = getattr(H, f"load_multiseason_{sport}")()
    hc, ac = ("abbr_home", "abbr_away") if "abbr_home" in df else ("home_abbr", "away_abbr")
    gid = next(c for c in ("game_id", "GAME_ID", "id", "game_pk") if c in df)
    who = {str(x[0]): (str(x[1]), str(x[2])) for x in df[[gid, ac, hc]].itertuples(index=False)}
    rows = [r for r in cap[sport] if r["date"] >= "2023-09-01" and not (sport == "nfl" and r["date"] >= NFL_FORWARD)]
    op = openers(sport, {r["date"] for r in rows}); by = {}; hit = 0
    for r in rows:
        k = (r["date"], *who.get(str(r["game_id"]), ("", "")))
        if k not in op: continue
        hit += 1
        for mk, x in pair(sport, r, *op[k]).items(): by.setdefault(mk, []).append(x)
    print(f"PROP {sport} matched", hit, "of", len(rows), flush=True)
    for mk, x in by.items():
        print(f"PROP {sport} {mk}", json.dumps(report(x, TEST_START[sport])), flush=True)


if __name__ == "__main__":
    for s in sys.argv[1:] or ["nba", "nhl", "mlb", "nfl"]:
        try: study(s)
        except Exception: print(f"PROP {s} ERROR", traceback.format_exc()[-1200:].replace("\n", " / "), flush=True)
