"""Edge study: which signals beat the market on past games?

1. Diagnose the NBA player-impact feed.
2. Fit the model-vs-market blend weight on data before the test window, then score the test window.
3. Test price edges: one book's price against the fair price implied by the other books.

NFL 2026 Weeks 16+ stay unscored: that is the project's forward-only test. Prints one JSON report.
"""
from __future__ import annotations
import json, math, sys, traceback
import numpy as np
from backtest import runner_v25 as R
from backtest import historical_data as H
from data import advanced
from markets.odds import american_to_decimal

TEST = {"nba": "untouched_test", "nhl": "untouched_test", "mlb": "untouched_test", "nfl": "historical_holdout_not_prospective"}
TEST_START = {"nba": "2026-03-16", "nhl": "2026-03-16", "mlb": "2026-08-16", "nfl": "2025-12-15"}
NFL_FORWARD = "2026-12-15"
logit = lambda p: np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))
expit = lambda x: 1 / (1 + np.exp(-x))


def nba_feed():
    out = {}
    try:
        df = advanced.nba_current_impact(2027)
        out["impact"] = {"rows": len(df), "cols": list(df.columns), "as_of_max": str(df["as_of"].max()), "null_ids": int(df["player_id"].isna().sum()), "sample": df.tail(1).astype(str).to_dict("records")}
    except Exception:
        out["impact_error"] = traceback.format_exc()[-700:]
    from models.nba import NBAEngine
    e = NBAEngine()
    out["season"] = e.season
    idx = e._load_player_index()
    src = {}
    for v in idx["by_team_name"].values():
        src[v["source"]] = src.get(v["source"], 0) + 1
    out["engine"] = {"loaded": idx["loaded"], "sdv_loaded": idx["sdv_loaded"], "sources": src}
    return out


def ll(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def boot(diff, dates, n=3000):
    rng = np.random.default_rng(7)
    u, inv = np.unique(dates, return_inverse=True)
    s = np.bincount(inv, diff); c = np.bincount(inv)
    i = rng.integers(0, len(u), (n, len(u)))
    m = s[i].sum(1) / c[i].sum(1)
    return [round(float(np.quantile(m, q)), 5) for q in (0.05, 0.95)]


def blend(sport, rows):
    out = {}
    for mk in ("ml", "spread", "total"):
        rs = [r for r in rows if r.get(f"p_{mk}") is not None and r.get(f"pc_{mk}") is not None and r.get(f"y_{mk}") is not None and not r.get(f"push_{mk}")]
        rs = [r for r in rs if not (sport == "nfl" and r["split"] == "untouched_test")]
        te = [r for r in rs if r["split"] == TEST[sport]]
        fi = [r for r in rs if r["split"] != TEST[sport] and r["date"] < TEST_START[sport]]
        if sport == "nfl":
            fi = [r for r in rs if r["split"] not in (TEST["nfl"], "untouched_test")]
        if len(fi) < 100 or len(te) < 30:
            out[mk] = {"n_fit": len(fi), "n_test": len(te)}; continue
        def arr(x):
            return (logit(np.array([r[f"p_{mk}"] for r in x])), logit(np.array([r[f"pc_{mk}"] for r in x])),
                    np.array([r[f"y_{mk}"] for r in x]), np.array([r["date"] for r in x]))
        a, b, y, d = arr(fi); A, B, Y, D = arr(te)
        grid = np.round(np.arange(-0.10, 0.6001, 0.01), 2)
        loss = [ll(expit(w * a + (1 - w) * b), y).mean() for w in grid]
        w = float(grid[int(np.argmin(loss))]); w0 = max(0.0, w)
        cur = {"nfl": .25, "nba": .3 if mk == "total" else .25}.get(sport, .3)
        f = lambda w, a, b: expit(w * a + (1 - w) * b)
        out[mk] = {"n_fit": len(fi), "n_test": len(te), "w_fit": w,
                   "fit_gain_ci": boot(ll(f(w0, a, b), y) - ll(expit(b), y), d) if w0 else None,
                   "test_ll": {"market": round(float(ll(expit(B), Y).mean()), 5), "current": round(float(ll(f(cur, A, B), Y).mean()), 5),
                               "fitted": round(float(ll(f(w0, A, B), Y).mean()), 5), "model_only": round(float(ll(expit(A), Y).mean()), 5)},
                   "current_vs_market_ci": boot(ll(f(cur, A, B), Y) - ll(expit(B), Y), D)}
    return out


def results(sport):
    if sport == "nba":
        df = H.load_multiseason_nba(); c = ("abbr_home", "abbr_away", "pts_home", "pts_away"); lo = "2023-10-01"
    elif sport == "nhl":
        df = H.load_multiseason_nhl(); c = ("home_abbr", "away_abbr", "home_score", "away_score"); lo = "2024-10-01"
    elif sport == "mlb":
        df = H.load_multiseason_mlb(); c = ("home_abbr", "away_abbr", "home_score", "away_score"); lo = "2024-03-01"
    else:
        df = H.load_multiseason_nfl(); c = ("home_abbr", "away_abbr", "home_score", "away_score"); lo = "2023-09-01"
    df = df[df["game_date"].astype(str) >= lo]
    if sport == "nfl":
        df = df[df["game_date"].astype(str) < NFL_FORWARD]
    seen = {}
    for _, r in df.iterrows():
        k = (str(r["game_date"])[:10], str(r[c[1]]), str(r[c[0]]))
        seen.setdefault(k, []).append((float(r[c[2]]), float(r[c[3]])))
    return {k: v[0] for k, v in seen.items() if len(v) == 1}   # doubleheaders are ambiguous: skip


POOL = []


def summary(x):
    p = np.array([b[4] for b in x])
    return {"n": len(x), "roi": round(float(p.mean()), 4), "ci90": boot(p, np.array([b[0] + b[1] for b in x])), "win": round(float((p > 0).mean()), 3), "avg_dec": round(float(np.mean([b[6] for b in x])), 2)}


def price_edges(sport):
    res = results(sport)
    odds = H.fetch_action_network_dates(sport, sorted({k[0] for k in res}), max_workers=6)
    bets = []; matched = 0; nb = {}
    for k, o in odds.items():
        if k not in res: continue
        hs, as_ = res[k]; matched += 1
        books = {b: q for b, q in o["per_book"].items() if b != "consensus"}
        nb[len(books)] = nb.get(len(books), 0) + 1
        for mk, la, pa, pb in (("ml", None, "ml_home", "ml_away"), ("spread", "spread_home", "spread_home_odds", "spread_away_odds"), ("total", "total", "over_odds", "under_odds")):
            q = {}
            for b, x in books.items():
                p1, p2 = x.get(pa), x.get(pb)
                if p1 is None or p2 is None or (la and x.get(la) is None): continue
                i1, i2 = 1 / american_to_decimal(p1), 1 / american_to_decimal(p2)
                if not 1.0 <= i1 + i2 <= 1.12: continue
                q[b] = (x.get(la) if la else 0.0, p1, p2, i1 / (i1 + i2))
            for b, (ln, p1, p2, _) in q.items():
                oth = [v[3] for n, v in q.items() if n != b and v[0] == ln]
                if len(oth) < 2: continue
                fair = float(expit(np.mean(logit(np.array(oth)))))
                diff = (hs - as_ if mk == "ml" else hs - as_ + ln if mk == "spread" else hs + as_ - ln)
                for p, price, s in ((fair, p1, 1), (1 - fair, p2, -1)):
                    dec = american_to_decimal(price); ev = p * dec - 1
                    pr = 0.0 if diff == 0 else (dec - 1 if diff * s > 0 else -1.0)
                    bets.append((k[0], mk, ev, pr, b, dec, k, s))
    out = {"games": matched, "books_per_game": nb, "by_threshold": {}}
    # One bet per game, market and side: the best price for the bettor.
    best = {}
    for b in bets:
        if b[2] <= 0.05:   # bigger gaps are nearly always stale or mistaken prices
            key = (b[6], b[1], b[7]); best[key] = max(best.get(key, b), b, key=lambda x: x[2])
    POOL.extend((sport, *b[:6]) for b in best.values())
    out["n"] = len(best)
    return out


def main():
    rep = {"nba_feed": nba_feed()}
    print("NBAFEED " + json.dumps(rep["nba_feed"]), flush=True)
    cap = {}
    R._run_challengers_for_sport = lambda sport, rows, **k: cap.__setitem__(sport, rows) or {}
    for sport, fn in (("nfl", R.run_nfl_v25), ("nba", R.run_nba_v25), ("nhl", R.run_nhl_v25), ("mlb", R.run_mlb_v25)):
        for label, job in (("BLEND", lambda: (fn(), blend(sport, cap[sport]))[1]), ("PRICE", lambda: price_edges(sport))):
            try:
                print(f"{label} {sport} " + json.dumps(job()), flush=True)
                if label == "BLEND":
                    rec = R._eval_split_records([r for r in cap[sport] if r["split"] == TEST[sport]], n_boot=200)["portfolio"]
                    k = rec["uncertainty_kelly_proportional"]
                    print(f"PORT {sport} " + json.dumps({"signals": rec["n_total_signals"], "act_strong": rec["n_actionable_strong"], "roi_act": rec["flat_roi_actionable_strong_pct"], "bets": k["n_bets"], "ret": k["total_return"]}), flush=True)
            except Exception:
                print(f"{label} {sport} ERROR " + traceback.format_exc()[-900:], flush=True)
    for name, f in (("negative ev", lambda b: b[3] <= 0), ("0-1%", lambda b: 0 < b[3] <= .01), ("1-5%", lambda b: .01 < b[3] <= .05), ("1-5% dec<=3", lambda b: .01 < b[3] <= .05 and b[6] <= 3), ("1-5% dec>3", lambda b: .01 < b[3] <= .05 and b[6] > 3)):
        for w, g in (("all", lambda b: True), ("before", lambda b: b[1] < TEST_START[b[0]]), ("test", lambda b: b[1] >= TEST_START[b[0]])):
            x = [b for b in POOL if f(b) and g(b)]
            if x: print("POOL", name, w, json.dumps(summary(x)), flush=True)
    for sp in TEST:
        x = [b for b in POOL if .01 < b[3] <= .05 and b[0] == sp]
        if x: print("POOL 1-5%", sp, json.dumps(summary(x)), flush=True)


if __name__ == "__main__":
    main()
