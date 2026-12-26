"""Replay the live NHL and MLB models on past games, using only what was known before each one.

The earlier study used simplified team-score models. This one rebuilds the live inputs walk-forward:
  NHL  5v5 and special-teams expected goals, finishing, back-to-backs, goalie goals saved above expected
  MLB  starting pitcher FIP, team runs, park factors
and compares the live rules with candidate fixes. Benchmark: the last pregame no-vig price.

Left out: MLB weather, platoon splits and bullpen fatigue (no past as-of data here). Park factors are recent
multi-year averages, so older seasons see them slightly early. The actual NHL starter is usually public about
an hour before the game, not earlier.
"""
from __future__ import annotations
import io, json, sys, traceback
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import requests
import config
from backtest import historical_data as H
from data import advanced, mlb as mlb_api
from markets.odds import american_to_decimal
from models.distributions import conditional_win_prob, game_pmfs, load_quant_defaults, settle_spread, settle_total, shrinkage
from models.elo import EloRatingEngine
from research.edge_study import boot, expit, ll, logit

TEST_START = {"nhl": "2026-03-16", "mlb": "2026-08-16"}
Q = load_quant_defaults()["weighting"]["shrinkage_k"]


def probs(sport, mh, ma, odds):
    pm = game_pmfs(sport, mh - ma, mh + ma, proj_home_score=mh, proj_away_score=ma)
    out = {"ml": pm["ml_home"]}
    if odds.get("spread_home") is not None:
        w, _, l = settle_spread(pm["margin_pmf"], float(odds["spread_home"])); out["spread"] = conditional_win_prob(w, l)
    if odds.get("total") is not None:
        o, _, u = settle_total(pm["total_pmf"], float(odds["total"])); out["total"] = conditional_win_prob(o, u)
    return out


def novig(o, a, b):
    if o.get(a) is None or o.get(b) is None:
        return None
    x, y = 1 / american_to_decimal(o[a]), 1 / american_to_decimal(o[b])
    return x / (x + y) if 1 <= x + y <= 1.15 else None


def record(date, odds, hs, as_, models):
    m, t = hs - as_, hs + as_
    r = {"date": date, "models": models, "odds": odds, "pc": {}, "y": {}}
    for k, a, b, d in (("ml", "ml_home", "ml_away", m), ("spread", "spread_home_odds", "spread_away_odds", None if odds.get("spread_home") is None else m + odds["spread_home"]),
                       ("total", "over_odds", "under_odds", None if odds.get("total") is None else t - odds["total"])):
        p = novig(odds, a, b)
        if p is not None and d is not None and abs(d) > 1e-9:
            r["pc"][k], r["y"][k] = p, float(d > 0)
    return r


# ---------------------------------------------------------------- NHL
def nhl_rows():
    sched = H.load_multiseason_nhl()
    path = H._download_cached(H.MONEYPUCK_ALL_TEAMS, H.HIST_CACHE_DIR / "mp_all_teams.csv", timeout=240)
    head = pd.read_csv(path, nrows=2)
    g = lambda *n: next((c for c in n if c in head.columns), None)
    ice, team = g("iceTime", "icetime"), g("playerTeam", "team")
    xf, xa = g("flurryScoreVenueAdjustedxGoalsFor", "xGoalsFor"), g("flurryScoreVenueAdjustedxGoalsAgainst", "xGoalsAgainst")
    cols = list(dict.fromkeys(["gameId", "season", "situation", ice, team, xf, xa, "xGoalsFor", "xGoalsAgainst", "goalsFor", "goalsAgainst"]))
    mp = pd.concat(c[c["season"] >= 2020] for c in pd.read_csv(path, usecols=cols, chunksize=200_000))
    mp = mp[mp["situation"].isin(["5on5", "5on4", "4on5", "all"])]
    norm = lambda a: H.norm_team("nhl", str(a).replace(".", ""))
    games = {}
    for r in mp.to_dict("records"):
        games.setdefault((str(int(r["gameId"])), norm(r[team])), {})[r["situation"]] = r
    gb = []
    for y in range(2021, 2028):
        try: gb.append(advanced.nhl_goalie_boxscores(y))
        except Exception as e: print("goalie box", y, repr(e)[:100])
    gb = pd.concat(gb, ignore_index=True)
    print("INFO goalie columns", list(gb.columns)[:40])
    tcol = next(c for c in ("team_abbr", "team_abbrev", "team", "team_abbreviation") if c in gb.columns) if any(c in gb.columns for c in ("team_abbr", "team_abbrev", "team", "team_abbreviation")) else None
    side = next((c for c in ("home_away", "home_or_away", "side") if c in gb.columns), None)
    box = {}
    def mins(x):
        s = str(x)
        if ":" in s: a, b = s.split(":")[:2]; return int(a) + int(b) / 60
        try: return float(s)
        except ValueError: return 0.0
    for r in gb.to_dict("records"):
        t = mins(r.get("toi"))
        if t > 0:
            key = norm(r[tcol]) if tcol else str(r[side]).lower()[:4]
            box.setdefault((str(int(r["game_id"])), key), []).append((int(r["player_id"]), t, float(r.get("shots_against") or 0), float(r.get("goals_against") or 0), str(r.get("starter")).lower() in ("true", "1", "1.0")))
    odds = H.fetch_action_network_dates("nhl", sorted({d for d in sched["game_date"] if d >= "2024-10-01"}), max_workers=8)
    k5, kg = Q["NHL_5v5_xgf_share"]["k"], Q["NHL_goalie_gsax"]["k"]
    zero = lambda: {"n": 0, "m5": 0., "xf5": 0., "xa5": 0., "mpp": 0., "xpp": 0., "mpk": 0., "xpk": 0., "gf": 0., "xfa": 0.}
    T, G, use, last, elo, season, rows, miss = {}, {}, {}, {}, EloRatingEngine("nhl"), None, [], 0
    old_T, L = {}, None
    def rate(num, mins_, lg, k): return shrinkage(num / (mins_ / 60) if mins_ else lg, mins_, lg, k)
    def ratings(t, lg, carry):
        s = dict(T.get(t) or zero())
        if carry and t in old_T:   # a third of last season's minutes keep counting
            for k in s: s[k] += old_T[t][k] / 3
        n = max(s["n"], 1)
        return {"xf": rate(s["xf5"], s["m5"], lg["x5"], k5), "xa": rate(s["xa5"], s["m5"], lg["x5"], k5), "pp": rate(s["xpp"], s["mpp"], lg["pp"], 120), "pk": rate(s["xpk"], s["mpk"], lg["pp"], 120),
                "fin": max(-.25, min(.25, .2 * (s["gf"] - s["xfa"]) / n))}
    def gsax(pid, carry):
        s = G.get(pid)
        if not s: return 0.0
        i = 0 if not carry else 3
        return shrinkage(s[i] / (s[i + 1] / 60), s[i + 2], 0.0, kg) if s[i + 1] > 0 else 0.0
    for r in sched.to_dict("records"):
        gid, d, h, a = str(r["game_id"]), r["game_date"], r["home_abbr"], r["away_abbr"]
        hs, as_ = float(r["home_score"]), float(r["away_score"])
        if r["season_end"] != season:
            if season: elo.regress_for_new_season(r["season_end"])
            old_T = T; T, use, last = {}, {}, {}
            for s in G.values(): s[0:3] = [0., 0., 0.]; s[3:6] = [x * .6 for x in s[3:6]]
            season = r["season_end"]
        o = odds.get((d, a, h))
        th, ta = T.get(h, zero()), T.get(a, zero())
        if L and o and th["n"] >= 4 and ta["n"] >= 4:
            tot = {k: sum(t[k] for t in T.values()) for k in zero()}
            lg = {"x5": tot["xf5"] / (tot["m5"] / 60), "pp": tot["xpp"] / (tot["mpp"] / 60)}
            day = pd.Timestamp(d); b2b = {t: last.get(t) == (day - pd.Timedelta(days=1)).strftime("%Y-%m-%d") for t in (h, a)}
            def expected(t, carry):
                x = sorted(use.get(t, {}).items(), key=lambda z: -z[1])
                if not x: return 0.0
                return (gsax(x[0][0], carry) + gsax(x[1][0], carry)) / 2 if b2b[t] and len(x) > 1 else gsax(x[0][0], carry)
            def actual(t, sd, carry):
                x = [b for b in box.get((gid, t), box.get((gid, sd), [])) if b[4]]
                return gsax(x[0][0], carry) if x else expected(t, carry)
            def mus(carry, goalie):
                H_, A_ = ratings(h, lg, carry), ratings(a, lg, carry)
                mh = (H_["xf"] + A_["xa"] - lg["x5"]) * .86 + (H_["pp"] + A_["pk"] - lg["pp"]) * .11 + H_["fin"]
                ma = (A_["xf"] + H_["xa"] - lg["x5"]) * .86 + (A_["pp"] + H_["pk"] - lg["pp"]) * .11 + A_["fin"]
                if b2b[h]: mh -= .06; ma += .06
                if b2b[a]: ma -= .12; mh += .13
                ma -= goalie(h, "home") * .85; mh -= goalie(a, "away") * .85
                f = config.SPORTS["nhl"].home_adv_pts / 2
                return max(1.4, min(4.8, mh + f)), max(1.4, min(4.8, ma - f))
            models = {"live": probs("nhl", *mus(False, lambda t, s: expected(t, False)), o),
                      "starter": probs("nhl", *mus(False, lambda t, s: actual(t, s, False)), o),
                      "starter+last season": probs("nhl", *mus(True, lambda t, s: actual(t, s, True)), o),
                      "usual goalie+last season": probs("nhl", *mus(True, lambda t, s: expected(t, True)), o)}
            models["elo"] = {"ml": float(elo.predict(h, a)["home_win_prob"])}
            rec = record(d, o, hs, as_, models)
            rec["game_id"] = gid
            rec["x"] = {"goalie_news": (actual(h, "home", True) - expected(h, True)) - (actual(a, "away", True) - expected(a, True)), "b2b": float(b2b[a]) - float(b2b[h])}
            rows.append(rec)
        elo.update(h, a, hs, as_)
        for t, sd in ((h, "home"), (a, "away")):
            s = games.get((gid, t))
            if not s or "all" not in s or "5on5" not in s: miss += 1; continue
            x = T.setdefault(t, zero()); e = s["5on5"]; al = s["all"]
            x["n"] += 1; x["m5"] += e[ice] / 60; x["xf5"] += e[xf]; x["xa5"] += e[xa]; x["gf"] += al["goalsFor"]; x["xfa"] += al["xGoalsFor"]
            if "5on4" in s: x["mpp"] += s["5on4"][ice] / 60; x["xpp"] += s["5on4"]["xGoalsFor"]
            if "4on5" in s: x["mpk"] += s["4on5"][ice] / 60; x["xpk"] += s["4on5"]["xGoalsAgainst"]
            gs = box.get((gid, t), box.get((gid, sd), [])); tt = sum(b[1] for b in gs)
            for pid, m, sh, ga, _ in gs:
                v = al["xGoalsAgainst"] * m / tt - ga
                q = G.setdefault(pid, [0.] * 6)
                for i in (0, 3): q[i] += v; q[i + 1] += m; q[i + 2] += sh
                u = use.setdefault(t, {}); u[pid] = u.get(pid, 0) + m
            L = True
            last[t] = d
    print("INFO nhl rows", len(rows), "unmatched team-games", miss, "odds", len(odds))
    return rows


# ---------------------------------------------------------------- MLB
def pitcher_logs(ids, year):
    cache = H.HIST_CACHE_DIR / f"mlb_plogs_{year}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    def one(chunk):
        for _ in range(3):
            try:
                r = requests.get(f"{mlb_api.BASE}/people", params={"personIds": ",".join(map(str, chunk)), "hydrate": f"stats(group=[pitching],type=[gameLog],season={year})"}, timeout=60)
                if r.status_code == 200: return r.json().get("people") or []
            except requests.RequestException: pass
        return []
    out = {}
    ids = sorted(ids)
    with ThreadPoolExecutor(6) as ex:
        for people in ex.map(one, [ids[i:i + 40] for i in range(0, len(ids), 40)]):
            for p in people:
                lg = []
                for st in p.get("stats") or []:
                    for sp in st.get("splits") or []:
                        s = sp.get("stat") or {}
                        lg.append([sp.get("date"), mlb_api.parse_ip(s.get("inningsPitched")), float(s.get("homeRuns") or 0), float(s.get("baseOnBalls") or 0) + float(s.get("hitBatsmen") or s.get("hitByPitch") or 0), float(s.get("strikeOuts") or 0)])
                out[str(p["id"])] = sorted(x for x in lg if x[0])
    cache.write_text(json.dumps(out))
    return out


def mlb_rows():
    df = H.load_multiseason_mlb()
    logs = {}
    for y in range(2023, 2027):
        x = df[df["season"] == y]; ids = {int(i) for c in ("home_pitcher_id", "away_pitcher_id") for i in x[c].dropna()}
        logs[y] = pitcher_logs(ids, y); print("INFO mlb pitchers", y, len(ids), len(logs[y]))
    by = H.fetch_action_network_games_by_date("mlb", sorted({d for d in df["game_date"] if d >= "2024-03-01"}), max_workers=8)
    odds = H.match_mlb_an_odds(df, by)
    def fip(pid, y, d, carry):
        if pid is None or pd.isna(pid): return 4.10
        t = np.zeros(4)
        for yr, w in ((y, 1.0),) + (((y - 1, .5),) if carry else ()):
            for x in logs.get(yr, {}).get(str(int(pid)), []):
                if x[0] < d: t += w * np.array(x[1:])
        ip, hr, bb, k = t
        return (ip * mlb_api.compute_fip(hr, bb, 0, k, ip) + 60 * 4.10) / (ip + 60)
    kp = Q["MLB_team"]["k"]; S, old, elo, season, rows = {}, {}, EloRatingEngine("mlb"), None, []
    def team(t, i, carry):
        s = S.get(t, [0, 0, 0]); n, v = s[2], s[i]
        if carry and t in old: n += old[t][2] / 3; v += old[t][i] / 3
        return shrinkage(v / n if n else 4.45, n * 38., 4.45, kp)
    for r in df.to_dict("records"):
        d, h, a, y = r["game_date"], r["home_abbr"], r["away_abbr"], r["season"]
        hs, as_ = float(r["home_score"]), float(r["away_score"])
        if y != season:
            if season: elo.regress_for_new_season(y)
            old, S, season = S, {}, y
        o = odds.get(str(r["game_id"]))
        if o and S.get(h, [0] * 3)[2] >= 5 and S.get(a, [0] * 3)[2] >= 5:
            pf = config.MLB_PARK_FACTORS.get(h, (1.0, 0))[0]; f = config.SPORTS["mlb"].home_adv_pts / 2
            def mus(cp, ct, use_sp=True):
                hf, af = (fip(r["home_pitcher_id"], y, d, cp), fip(r["away_pitcher_id"], y, d, cp)) if use_sp else (4.10, 4.10)
                hp = .6 * hf / 4.10 * 4.45 + .4 * team(h, 1, ct); ap = .6 * af / 4.10 * 4.45 + .4 * team(a, 1, ct)
                return max(1.8, min(9.5, team(h, 0, ct) * ap / 4.45 * pf + f)), max(1.8, min(9.5, team(a, 0, ct) * hp / 4.45 * pf - f))
            models = {"live": probs("mlb", *mus(False, False), o), "no pitchers": probs("mlb", *mus(False, False, False), o),
                      "pitcher last season": probs("mlb", *mus(True, False), o), "pitcher+team last season": probs("mlb", *mus(True, True), o)}
            models["elo"] = {"ml": float(elo.predict(h, a)["home_win_prob"])}
            rec = record(d, o, hs, as_, models)
            rec["game_id"] = str(r["game_id"])
            rec["x"] = {"sp_gap": fip(r["away_pitcher_id"], y, d, True) - fip(r["home_pitcher_id"], y, d, True)}
            rows.append(rec)
        elo.update(h, a, hs, as_)
        for t, x, z in ((h, hs, as_), (a, as_, hs)):
            s = S.setdefault(t, [0., 0., 0]); s[0] += x; s[1] += z; s[2] += 1
    print("INFO mlb rows", len(rows), "odds", len(odds))
    return rows


# ---------------------------------------------------------------- scoring
def offset_fit(X, off, y, lam=5.0):
    b = np.zeros(X.shape[1])
    for _ in range(50):
        p = expit(off + X @ b); g = X.T @ (y - p) - lam * b
        b += np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X + lam * np.eye(len(b)), g)
    return b


def score(sport, rows):
    cut = TEST_START[sport]
    names = list(rows[0]["models"])
    for mk in ("ml", "spread", "total"):
        for nm in names + (["best+elo"] if mk == "ml" else []):
            get = (lambda r: r["models"][nm].get(mk)) if nm != "best+elo" else (lambda r: float(expit((logit(r["models"][names[2]]["ml"]) + logit(r["models"]["elo"]["ml"])) / 2)))
            rs = [r for r in rows if mk in r["pc"] and get(r) is not None]
            if not rs: continue
            z = lambda q: (logit(np.array([get(r) for r in q])), logit(np.array([r["pc"][mk] for r in q])), np.array([r["y"][mk] for r in q]), np.array([r["date"] for r in q]), q)
            fi, te = z([r for r in rs if r["date"] < cut]), z([r for r in rs if r["date"] >= cut])
            grid = np.round(np.arange(-.1, .801, .01), 2)
            w = float(grid[int(np.argmin([ll(expit(w * fi[0] + (1 - w) * fi[1]), fi[2]).mean() for w in grid]))]); w0 = max(0., w)
            mix = lambda s: expit(w0 * s[0] + (1 - w0) * s[1])
            out = {"n": [len(fi[2]), len(te[2])], "model_ll": [round(float(ll(expit(s[0]), s[2]).mean()), 5) for s in (fi, te)], "market_ll": [round(float(ll(expit(s[1]), s[2]).mean()), 5) for s in (fi, te)], "w": w}
            if w0 > 0:
                for lab, s in (("fit", fi), ("test", te)):
                    out[lab + "_gain"] = [round(float((ll(mix(s), s[2]) - ll(expit(s[1]), s[2])).mean()), 5), boot(ll(mix(s), s[2]) - ll(expit(s[1]), s[2]), s[3])]
                    p, bets = mix(s), []
                    keys = {"ml": ("ml_home", "ml_away"), "spread": ("spread_home_odds", "spread_away_odds"), "total": ("over_odds", "under_odds")}[mk]
                    for i, r in enumerate(s[4]):
                        for q, k, win in ((p[i], keys[0], s[2][i] == 1), (1 - p[i], keys[1], s[2][i] == 0)):
                            dc = american_to_decimal(r["odds"][k])
                            if q * dc - 1 > .02: bets.append((dc - 1 if win else -1., r["date"]))
                    if len(bets) > 20: out[lab + "_bets"] = {"n": len(bets), "roi": round(float(np.mean([b[0] for b in bets])), 4), "ci90": boot(np.array([b[0] for b in bets]), np.array([b[1] for b in bets]))}
            print(f"FULL {sport} {mk} | {nm} | " + json.dumps(out), flush=True)
    # Does the news itself add anything the price has missed?
    rs = [r for r in rows if "ml" in r["pc"]]; ks = list(rs[0]["x"])
    X = np.array([[r["x"][k] for k in ks] for r in rs]); off = logit(np.array([r["pc"]["ml"] for r in rs])); y = np.array([r["y"]["ml"] for r in rs]); d = np.array([r["date"] for r in rs])
    f = d < cut; sd = X[f].std(0) + 1e-9; X = X / sd; b = offset_fit(X[f], off[f], y[f])
    df = ll(expit(off[~f] + X[~f] @ b), y[~f]) - ll(expit(off[~f]), y[~f])
    print(f"NEWS {sport} " + json.dumps({"features": ks, "coef_per_sd": [round(float(v), 4) for v in b], "se": [round(float(v), 4) for v in 1 / np.sqrt((X[f] ** 2 * .24).sum(0))], "test_gain": round(float(df.mean()), 5), "ci": boot(df, d[~f])}), flush=True)


if __name__ == "__main__":
    for sp, fn in (("nhl", nhl_rows), ("mlb", mlb_rows)):
        try:
            score(sp, fn())
        except Exception:
            print("ERROR", sp, traceback.format_exc()[-1800:], flush=True)
