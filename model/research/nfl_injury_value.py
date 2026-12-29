"""What is a missing NFL player (not the quarterback) worth, how often do listed players really sit, and does his replacement matter?

Decided before looking:
 * Fitted on 2014-20, judged on 2021-26. Base = the live margin recipe (half quarterback-aware rating, half Elo), with the quarterbacks who started.
 * Missing = Out or Doubtful on the final report, or on a reserve list that week. Questionable counts at the rate such players really sat.
 * His role = snap share in games he played this season (last season early on). "Fresh" = only the part of that role the rating's recent games still include,
   so someone out for two months costs little. Returning players are the mirror image.
 * Pay (share of the cap when signed) stands in for quality, his minus the man who takes most of his snaps' position group.
 * A new rule needs a smaller miss on 2021-26 than TODAY'S rule in 90% of reshuffles, and better in most seasons.
"""
import io, traceback
from collections import defaultdict
import numpy as np, pandas as pd
import config
from data import advanced, http
from models import nfl_rating as R, nfl as N
from models.elo import EloRatingEngine
from research.factor_lab import say
from research.factor_lab2 import boot
REL = "https://github.com/nflverse/nflverse-data/releases/download/"
grab = lambda p, **k: pd.read_csv(io.BytesIO(http.get(REL + p, as_json=False, cache_seconds=86400, timeout=120)), low_memory=False, **k)
GR = {"T": "OT", "OT": "OT", "LT": "OT", "RT": "OT", "G": "IOL", "OG": "IOL", "C": "IOL", "OL": "IOL", "WR": "WR", "TE": "TE", "RB": "RB", "FB": "RB", "HB": "RB", "DE": "EDGE", "EDGE": "EDGE", "OLB": "EDGE", "DT": "DT", "NT": "DT", "DL": "DT", "LB": "LB", "ILB": "LB", "MLB": "LB", "CB": "CB", "DB": "CB", "S": "S", "FS": "S", "SS": "S"}
OFF = ["OT", "IOL", "WR", "TE", "RB"]; DEF = ["EDGE", "DT", "LB", "CB", "S"]; ALL = OFF + DEF
nz = config.norm_nfl


def ols(X, y):
    X = np.asarray(X, float); y = np.asarray(y, float); X1 = np.c_[np.ones(len(X)), X]; A = np.linalg.pinv(X1.T @ X1); b = A @ X1.T @ y; e = y - X1 @ b; return b[1:], (b / np.sqrt(np.diag(A) * (e @ e) / (len(y) - X1.shape[1])))[1:]


def load():
    pl = grab("players/players.csv"); say("players cols", [c for c in pl.columns if "id" in c]); p2g = {a: b for a, b in zip(pl.pfr_id, pl.gsis_id) if isinstance(a, str) and isinstance(b, str)}
    S, I, W = [], [], []
    for y in range(2013, 2027):
        S.append(grab(f"snap_counts/snap_counts_{y}.csv")); I.append(grab(f"injuries/injuries_{y}.csv"))
        try: W.append(grab(f"weekly_rosters/roster_weekly_{y}.csv")[["season", "week", "team", "gsis_id", "status", "position"]])
        except Exception as e: say("no weekly roster", y, repr(e)[:80])
    s, i, w = (pd.concat(x) for x in (S, I, W)); s["pid"] = s.pfr_player_id.map(p2g); s = s[s.pid.notna()]; s["g"] = s.position.map(GR); say("snap rows matched", len(s), "roster statuses", w.status.value_counts().head(12).to_dict(), "inj", i.report_status.value_counts().to_dict())
    c = pd.read_csv(io.BytesIO(http.get(REL + "contracts/historical_contracts.csv.gz", as_json=False, cache_seconds=86400, timeout=120)), compression="gzip", low_memory=False); say("contract cols", list(c.columns))
    if "gsis_id" not in c: c["gsis_id"] = c.otc_id.map({a: b for a, b in zip(pl.get("otc_id", []), pl.gsis_id)})
    c = c[c.gsis_id.notna() & c.apy_cap_pct.notna()].sort_values("year_signed"); pay = defaultdict(list)
    for q, y, a in zip(c.gsis_id, c.year_signed, c.apy_cap_pct): pay[q].append((y, float(a)))
    return s, i, w, pay


def base(G):
    rows = []; elo = EloRatingEngine("nfl"); db = {}
    for y in range(2013, 2027):
        p = advanced.nflverse_pbp(y); db[y] = R.dropbacks(p); del p
    E = {}
    for r in G.sort_values(["season", "week", "gameday", "gametime"]).itertuples():
        q = elo.predict(r.home_team, r.away_team, neutral=r.location == "Neutral"); E[r.game_id] = (q["proj_margin"], q["proj_total"]); elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=r.season)
    for off, ys in ((7, range(2014, 2021)), (0, range(2021, 2027))):
        lo = 2020 - off; g = G[G.season >= lo].copy(); g["season"] += off; P = pd.concat([d.assign(season=d.season + off) for y, d in db.items() if y >= lo])
        for y in ys:
            for w in sorted(G[G.season == y].week.unique()):
                m = R.NFLRating(g, P, y + off, int(w))
                for r in G[(G.season == y) & (G.week == w)].itertuples():
                    vh, va = m.value(r.home_qb_id), m.value(r.away_qb_id); x = m.margin(r.home_team, r.away_team, vh, va, r.location == "Neutral", (r.home_rest or 7) - (r.away_rest or 7))
                    if x is None: continue
                    rh, ra = m.recent(r.home_team), m.recent(r.away_team); q = R.ELO_QB * ((vh - (vh if rh is None else rh)) - (va - (va if ra is None else ra)))
                    rows.append(dict(gid=r.game_id, season=y, week=w, day=r.gameday, h=r.home_team, a=r.away_team, y=r.home_score - r.away_score, t=r.home_score + r.away_score, ours=.5 * x + .5 * (E[r.game_id][0] + q), ours_t=E[r.game_id][1], line=r.spread_line, total=r.total_line, gt=r.game_type))
    return pd.DataFrame(rows)


def main():
    G = advanced.nflverse_games(); G = G[(G.season >= 2012) & G.home_score.notna()].copy()
    for c in ("home_team", "away_team"): G[c] = G[c].map(nz)
    s, inj, ros, pay = load()
    for x in (s, inj, ros): x["team"] = x.team.map(nz)
    st = {(a, b, c, d): (e, f) for a, b, c, d, e, f in zip(inj.season, inj.week, inj.team, inj.gsis_id, inj.report_status, inj.practice_status)}
    res = {(a, b, c, d) for a, b, c, d, e in zip(ros.season, ros.week, ros.team, ros.gsis_id, ros.status) if e in ("RES", "PUP", "SUS", "NON", "RSN", "RSR")}
    s["pct"] = np.where(s.g.isin(OFF), s.offense_pct, s.defense_pct); tm = {k: dict(zip(v.pid, zip(v.g, v.pct))) for k, v in s[s.g.notna()].groupby(["season", "week", "team"])}
    def wage(p, y): v = [a for u, a in pay.get(p, []) if u <= y]; return min(v[-1], .25) * 100 if v else .35
    sched = defaultdict(list)
    for k in sorted(tm): sched[k[2]].append(k)
    F, sit = {}, []
    for t, ks in sched.items():
        for n, k in enumerate(ks):
            if k[0] < 2014: continue
            past = [x for x in ks[max(0, n - 10):n] if x[0] == k[0]] or [x for x in ks[max(0, n - 8):n]]
            now = [x for x in ks[max(0, n - 10):n]]
            if not past: continue
            wt = np.array([.5 ** ((len(now) - 1 - i) / 6) * (.6 if x[0] < k[0] else 1) for i, x in enumerate(now)]); wt /= wt.sum()
            cand = {p for x in past for p in tm[x]}; f = defaultdict(float); groups = defaultdict(list)
            for p in cand:
                g = [tm[x][p] for x in past if p in tm[x]][-1][0]; played = [tm[x][p][1] for x in past if p in tm[x] and tm[x][p][1] > 0]
                if not played: continue
                role = (np.mean(played[-6:]) * len(played[-6:]) + .3) / (len(played[-6:]) + 1); inwin = sum(q * tm[x][p][1] for q, x in zip(wt, now) if p in tm[x]); a = st.get((*k, p)); rs, pr = a if a else (None, None); r0 = (*k, p) in res
                if a and isinstance(rs, str) and role >= .3: sit.append(dict(season=k[0], g=g, rs=rs, pr=str(pr)[:22], sat=float(p not in tm[k] or tm[k][p][1] == 0), role=role))
                live = 1. if r0 or rs == "Out" else .75 if rs == "Doubtful" else .5 if rs == "Questionable" else 0.; true = 1. if r0 or rs == "Out" else .97 if rs == "Doubtful" else (.3 if rs == "Questionable" else 0.)
                gone = n > 1 and all(p not in tm[x] for x in ks[n - 2:n]); groups[g].append((p, role, true, inwin))
                POS = {"OT": .65, "IOL": .41, "WR": .65, "TE": .4, "RB": .4, "EDGE": .6, "DT": .45, "LB": .4, "CB": .65, "S": .45}[g]; sh = np.mean(played) * len(played) / (len(played) + 3) + .65 * 3 / (len(played) + 3); mult = np.clip(sh / .72, .25, 1.35)
                f["live"] += POS * mult * live * (.2 if r0 and gone else 1); f["live_o" if g in OFF else "live_d"] += POS * mult * live * (.2 if r0 and gone else 1); f["live_true"] += POS * mult * true * (.2 if r0 and gone else 1); f["live_fresh"] += POS * mult * true * min(1, inwin / max(role, .05))
                if true > 0:
                    f["m_" + g] += true * role; f["f_" + g] += true * min(inwin, role); f["fo_" if g in OFF else "fd_"] += true * min(inwin, role)
                back = max(0., role - inwin) * (1 - true) if (p in tm[k] or not r0) and true == 0 else 0.
                f["back_" + g] += back; f["bk"] += back
                f["out_n_" + ("OL" if g in ("OT", "IOL") else "DB" if g in ("CB", "S") else "x")] += live >= .75 and not (r0 and gone)
            for g, L in groups.items():
                healthy = sorted((x for x in L if x[2] < .5), key=lambda x: -x[1]); rep = healthy[{"OT": 2, "IOL": 3, "WR": 3, "TE": 1, "RB": 1, "EDGE": 2, "DT": 2, "LB": 2, "CB": 2, "S": 2}[g]:][:2]; rp = np.mean([wage(x[0], k[0]) for x in rep]) if rep else .35
                for p, role, tr, iw in L:
                    if tr > 0: v = max(0., wage(p, k[0]) - rp); f["pay"] += tr * min(iw, role) * v; f["pay_o" if g in OFF else "pay_d"] += tr * min(iw, role) * v
            for q in ("live", "live_true", "live_fresh"): f[q] += .45 * max(0, f["out_n_OL"] - 1) + .45 * max(0, f["out_n_DB"] - 1)
            F[k] = dict(f)
    q = pd.DataFrame(sit); q["era"] = np.where(q.season < 2021, "2014-20", "2021-26")
    for (e, r), x in q.groupby(["era", "rs"]): say("SAT", e, r, len(x), f"{x.sat.mean():.0%}")
    for (e, r, p), x in q[q.rs == "Questionable"].groupby(["era", "rs", "pr"]): say("SAT", e, r, p, len(x), f"{x.sat.mean():.0%}")
    for g, x in q[q.rs == "Questionable"].groupby("g"): say("SAT Questionable by position", g, len(x), f"{x.sat.mean():.0%}")
    d = base(G); names = sorted({c for v in F.values() for c in v}); say("base", len(d), "miss", round(float((d.y - d.ours).abs().mean()), 2), "line", round(float((d.y - d.line).abs().mean()), 2))
    for c in names: H = [F.get((y, w, h), {}).get(c, 0.) for y, w, h in zip(d.season, d.week, d.h)]; A = [F.get((y, w, a), {}).get(c, 0.) for y, w, a in zip(d.season, d.week, d.a)]; d[c] = np.array(A) - np.array(H); d["s" + c] = np.array(A) + np.array(H)
    d["left"] = d.y - d.ours; d["lleft"] = d.y - d.line; d = d[(d.season > 2014) | (d.week > 4)]; o, n = d[d.season < 2021], d[d.season >= 2021]; say("games", len(o), len(n), "average side today's rule charges", round(float(d.slive.mean() / 2), 2))
    allin = lambda z, p: z[[p + g for g in ALL]].sum(axis=1)
    for p in ("m_", "f_", "back_"): d[p + "all"] = allin(d, p); d["s" + p + "all"] = d[["s" + p + g for g in ALL]].sum(axis=1)
    o, n = d[d.season < 2021], d[d.season >= 2021]
    for c in ("live", "live_true", "live_fresh", "m_all", "f_all", "back_all", "pay"):
        (b, t), (b2, t2), (b3, t3) = ols(o[[c]], o.left), ols(n[[c]], n.left), ols(n[[c]], n.lleft); say(f"SLOPE {c:11s} old {b[0]:+.2f} (t {t[0]:+.1f}) new {b2[0]:+.2f} (t {t2[0]:+.1f}) | past the line, new {b3[0]:+.2f} (t {t3[0]:+.1f}) | side avg {d['s' + c].mean() / 2:.2f}")
    for cs in (["f_" + g for g in ALL], ["f_all", "back_all", "pay"], ["m_all", "f_all"], ["fo_", "fd_"], ["pay_o", "pay_d", "f_all"]):
        for lab, z in (("old", o), ("new", n), ("all", d)): b, t = ols(z[cs], z.left); say("JOINT", lab, " ".join(f"{c} {x:+.2f}({y:+.1f})" for c, x, y in zip(cs, b, t)))
    def move(cs, ridge=0.):
        X = o[cs].values.astype(float); w = np.linalg.solve(X.T @ X + ridge * np.eye(len(cs)), X.T @ o.left.values); return n[cs].values @ w, w
    M = {"no injuries": np.zeros(len(n)), "today": n.live.values, "today, true sit rates": n.live_true.values, "true rates + fresh": n.live_fresh.values}
    for k in ("live", "live_true", "live_fresh", "f_all", "m_all"): M["scaled " + k], w = move([k]); say("fitted", k, np.round(w, 2))
    for lab, cs, r in (("fresh + back + pay", ["f_all", "back_all", "pay"], 0), ("fresh + pay", ["f_all", "pay"], 0), ("by position", ["f_" + g for g in ALL], 60.), ("by position + pay", ["f_" + g for g in ALL] + ["pay"], 60.), ("pay only", ["pay"], 0)): M[lab], w = move(cs, r); say("fitted", lab, np.round(w, 2))
    y = n.left.values; ref = (y - M["today"]) ** 2
    for k, v in M.items():
        g = ref - (y - v) ** 2; lo, hi = boot(g, n.day.values); big = np.abs(n.live.values) >= 1.5; se = pd.Series(g).groupby(n.season.values).mean(); say(f"JUDGE {k:22s} miss {np.abs(y - v).mean():.3f} rmse {np.sqrt(((y - v) ** 2).mean()):.3f} | sq gain over today {g.mean():+.2f} (90% {lo:+.2f} to {hi:+.2f}) better in {(se > 0).sum()}/{len(se)} | lopsided injuries n={big.sum()} miss {np.abs((y - v)[big]).mean():.2f} | avg move {np.abs(v).mean():.2f}")
    for lab, z in (("old", d[d.season < 2021]), ("new", d[d.season >= 2021])):      # against the closing spread: the healthier side
        for cut in (1, 1.5, 2, 3):
            x = z[(z.live_fresh.abs() >= cut) & (z.lleft != 0)]; w = (x.lleft * np.sign(x.live_fresh)) > 0; say("ATS healthier team", lab, f"edge {cut}+", len(x), f"{w.mean():.1%}", x.assign(w=w).groupby("season").w.mean().round(2).to_dict())
    # What the site really did: the injury list moved only the rating half, so half of "today" reached the published margin.
    y = n.left.values; ref = (y - .5 * n.live.values) ** 2
    for lab, v in (("full today", n.live.values), ("role + pay, fitted 2014-20", n[["f_all", "pay"]].values @ np.linalg.lstsq(o[["f_all", "pay"]].values, o.left.values, rcond=None)[0]), ("role + pay, final", n[["f_all", "pay"]].values @ np.array([.52, .163]))):
        g = ref - (y - v) ** 2; lo, hi = boot(g, n.day.values); big = np.abs(v) >= 2; se = pd.Series(g).groupby(n.season.values).mean(); a0, a1 = np.abs(y - .5 * n.live.values), np.abs(y - v)
        say(f"SITE {lab}: miss {a0.mean():.3f} -> {a1.mean():.3f}, sq gain {g.mean():+.2f} (90% {lo:+.2f} to {hi:+.2f}), seasons {(se > 0).sum()}/{len(se)}; games it moves 2+: n={big.sum()} miss {a0[big].mean():.2f} -> {a1[big].mean():.2f}")
    d["tl"] = d.t - d.ours_t; d["tll"] = d.t - d.total
    # Totals. Today: 0.35 of each player's value, down for offense and up for defense. New: two rates fitted on 2014-20.
    d["tod"] = .35 * (d.slive_d - d.slive_o); o, n = d[d.season < 2021], d[d.season >= 2021]
    for cs in (["sfo_", "sfd_"], ["sfd_"], ["spay_o", "spay_d"], ["sfo_", "sfd_", "spay_o", "spay_d"]):
        b, t = ols(o[cs], o.tl); b2, t2 = ols(n[cs], n.tl); ba, ta = ols(d[cs], d.tl); v = (n[cs] - o[cs].mean()).values @ b; y0 = (n.tl - o.tl.mean()).values; now = (n.tod - o.tod.mean()).values; ref = (y0 - now) ** 2
        for lab, m in (("none", 0 * v), ("today", now), ("new", v), ("new x.75", .75 * v)):
            g = ref - (y0 - m) ** 2; lo, hi = boot(g, n.day.values); se = pd.Series(g).groupby(n.season.values).mean(); say("TJUDGE", cs, lab, np.round(b, 2), np.round(b2, 2), "all", np.round(ba, 2), np.round(ta, 1), f"miss {np.abs(y0 - m).mean():.3f} sq gain over today {g.mean():+.2f} (90% {lo:+.2f} to {hi:+.2f}) seasons {(se > 0).sum()}/{len(se)}")
    for lab, z in (("old", o), ("new", n)):
        q = z[z.tll.notna() & (z.tll != 0)]
        for cut in (2, 2.5, 3, 3.5, 4): x = q[q.sfd_ >= cut]; say("OVERS defenders out", lab, cut, len(x), f"{(x.tll > 0).mean():.1%}", (x.tll > 0).groupby(x.season).mean().round(2).to_dict()) if len(x) else None
        for cut in (.5, 1, 1.5, 2): x = q[(q.sfd_ - q.sfo_) >= cut]; say("OVERS defense minus offense out", lab, cut, len(x), f"{(x.tll > 0).mean():.1%}")
    # settings for use: all seasons
    b, t = ols(d[["f_all", "pay"]], d.left); say("FINAL margin f_all, pay", np.round(b, 3), np.round(t, 1)); b, t = ols(d[["f_all", "pay"]], d.lleft); say("same, past the line", np.round(b, 3), np.round(t, 1))
    for lab, z in (("old", d[d.season < 2021]), ("new", d[d.season >= 2021])):
        for y_ in ("tl", "tll"): b, t = ols(z[["sfo_", "sfd_"]], z[y_]); say("TOTAL", lab, "ours" if y_ == "tl" else "line", f"offense out {b[0]:+.2f}({t[0]:+.1f}) defense out {b[1]:+.2f}({t[1]:+.1f})")


if __name__ == "__main__":
    try: main()
    except Exception: say("ERROR", traceback.format_exc()[-1800:].replace("\n", " / "))
