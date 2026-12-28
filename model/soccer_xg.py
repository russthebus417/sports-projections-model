"""Soccer attack and defence ratings from goals and shot quality (xG), used for every league but the Champions League.

Each finished match counts as 70% xG and 30% goals. All of a league's matches from about two seasons are fitted together, with recent ones
counting more. Settings were picked on the 2025 seasons and tested on the 2026 ones (research/soccer_ratings.py, README).
Match totals come from PitchAPI (https://pitchapi.dev). New ones are fetched only when the PITCHAPI_API_KEY secret is set; the key is never saved or printed.
"""
from __future__ import annotations

import difflib
import json
import math
import os
import re
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

BASE = "https://api.pitchapi.dev/v1"
SEED = Path(__file__).parent / "models" / "soccer_xg_seed.json"      # matches up to the day this went live, and which ESPN club is which
HALF, MIX, RIDGE, MIN_GAMES = 365, .7, 4., 5
STALE_DAYS = 75            # no match for this long: the league is between seasons and squads have changed
REFRESH, MAX_NEW, MAX_SECONDS = 1800, 120, 60
VERSION = "soccer-xg-ratings-v1"
LIMITS = ((.3, 4.), (.25, 4.))


def fit(h, a, yh, ya, w, n, ridge, prior_home=.2):
    """Poisson fit of log goals = level + home edge + attack - defence. Returns a function giving expected goals for each side."""
    x = np.zeros(2 * n + 2); x[-2] = np.log(max(.5, np.average((yh + ya) / 2, weights=w))) - prior_home / 2; x[-1] = prior_home; x0 = x.copy(); m = len(h); i = np.arange(m)
    X = np.zeros((2 * m, 2 * n + 2)); X[i, h] = 1; X[i, n + a] = -1; X[i, -1] = 1; X[m + i, a] = 1; X[m + i, n + h] = -1; X[:, -2] = 1; y, W = np.r_[yh, ya], np.r_[w, w]; pen = np.full(2 * n + 2, ridge); pen[-2] = .01; pen[-1] = 10.
    for _ in range(6):
        mu = np.exp(np.clip(X @ x, -3, 2)); x = x + np.linalg.solve((X * (W * mu)[:, None]).T @ X + np.diag(pen), X.T @ (W * (y - mu)) - pen * (x - x0))
    f = lambda p, q, home=1.: (np.exp(x[-2] + home * x[-1] + x[p] - x[n + q]), np.exp(x[-2] + x[q] - x[n + p]))
    f.attack, f.defence, f.level, f.home = x[:n], x[n:2 * n], float(x[-2]), float(x[-1]); return f


def team_xg(match, payload):
    """[home xG, away xG, extra time?] or None if the shot list isn't usable. Own goals aren't chances."""
    ids = [(match.get(s) or {}).get("id") for s in ("home_team", "away_team")]; total = dict.fromkeys(ids, 0.); seen, late, shots, blank = set(), False, 0, 0
    if None in ids or ids[0] == ids[1]: return None
    for i, p in enumerate(payload.get("periods") or []):
        for s in p.get("shots") or []:
            if s.get("id") in seen: continue
            seen.add(s.get("id")); late |= i >= 2 or (s.get("minute") or 0) > 90 and not s.get("minute_added")
            if s.get("is_own_goal"): continue
            v = s.get("expected_goals"); shots += 1
            if s.get("team_id") not in total: return None
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1: blank += 1; continue
            total[s["team_id"]] += v
    return [round(total[ids[0]], 3), round(total[ids[1]], 3), late] if shots >= 5 and blank / shots <= .1 else None


def plain(name) -> str:
    s = unicodedata.normalize("NFKD", str(name or "").replace("ø", "o").replace("ß", "ss")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s); words = [w for w in s.split() if w not in ("fc", "cf", "afc", "sc", "ac", "as", "ssc", "cd", "ud", "rcd", "sv", "vfb", "vfl", "tsg", "calcio", "club", "de", "the", "1", "04", "05", "07", "1899", "1909", "1913")]
    return " ".join(words) or s.strip()


def same_club(names: list[str], known: dict[str, str]) -> str | None:
    """The one club whose name clearly matches, or None. A wrong match would be worse than none."""
    score = []
    for i, k in known.items():
        q = plain(k); best = max((1. if plain(n) == q else difflib.SequenceMatcher(None, plain(n), q).ratio() + (.15 if set(plain(n).split()) & set(q.split()) else 0) for n in names if plain(n)), default=0); score.append((min(best, 1.), i))
    score.sort(reverse=True)
    return score[0][1] if score and score[0][0] >= .8 and (len(score) == 1 or score[0][0] - score[1][0] >= .08) else None


def load(path: Path | None) -> dict:
    """{"checked": seconds, "leagues": {code: {"id", "names": {id: name}, "matches": {id: [day, home, away, goals, goals, xg, xg]}}}, "clubs": {ESPN id: club id}}"""
    store = json.loads(SEED.read_text())
    try: saved = json.loads(path.read_text()) if path and path.exists() else {}
    except (OSError, ValueError): saved = {}
    store["checked"] = saved.get("checked", 0)
    for code, lg in (saved.get("leagues") or {}).items():
        if code in store["leagues"]: store["leagues"][code]["matches"].update(lg.get("matches") or {}); store["leagues"][code]["names"].update(lg.get("names") or {})
    return store


def save(store: dict, path: Path) -> None:
    """Only what the seed file doesn't have, so this stays small."""
    seed = json.loads(SEED.read_text())["leagues"]; new = {c: {"names": {k: v for k, v in lg["names"].items() if k not in seed[c]["names"]}, "matches": {k: v for k, v in lg["matches"].items() if k not in seed[c]["matches"]}} for c, lg in store["leagues"].items()}
    path.write_text(json.dumps({"source": "PitchAPI (https://pitchapi.dev)", "checked": store["checked"], "leagues": new}, separators=(",", ":")) + "\n")


def refresh(store: dict, key: str, session=None, now: float | None = None) -> int:
    """Add newly finished matches. Any trouble leaves the store as it was; the next update tries again."""
    import requests
    s = session or requests.Session(); head = {"X-API-KEY": key}; began = time.time(); now = now or began; added = 0
    if now - store.get("checked", 0) < REFRESH: return 0
    def get(path):
        r = s.get(BASE + path, headers=head, timeout=12)
        if r.status_code != 200: raise RuntimeError(f"HTTP {r.status_code}")
        return r.json()["data"]
    for code, lg in store["leagues"].items():
        try:
            data = get(f"/leagues/{lg['id']}/matches"); rows = data if isinstance(data, list) else data.get("matches") or []
            for m in rows:
                if m.get("status") != "finished" or m.get("id") in lg["matches"] or m.get("score_home") is None or m.get("score_away") is None: continue
                if added >= MAX_NEW or time.time() - began > MAX_SECONDS: return added      # the rest next time; "checked" stays old on purpose
                v = team_xg(m, get(f"/matches/{m['id']}/shots"))
                if not v or v[2]:
                    if datetime.fromisoformat(m["time_utc"].replace("Z", "+00:00")).timestamp() > now - 2 * 86400: continue      # shots can arrive late
                    v = [None, None, False] if not v else v
                h, a = m["home_team"], m["away_team"]; lg["names"].update({h["id"]: h.get("name") or "", a["id"]: a.get("name") or ""})
                lg["matches"][m["id"]] = [m["time_utc"][:10], h["id"], a["id"], int(m["score_home"]), int(m["score_away"]), v[0], v[1]]; added += 1
        except Exception as e: print(f"WARNING: soccer xG for {code} not refreshed: {type(e).__name__}{' ' + str(e) if isinstance(e, RuntimeError) else ''}"); continue
    store["checked"] = int(now); return added


class Ratings:
    def __init__(self, store: dict, today: date, ridge: float = RIDGE):
        self.store, self.today, self.fits = store, today, {}
        self.ridge = ridge

    def _league(self, code: str):
        if code not in self.fits:
            lg = self.store["leagues"].get(code); rows = [m for m in (lg or {}).get("matches", {}).values() if m[0] < self.today.isoformat()]; last = max((m[0] for m in rows), default="")
            if len(rows) < 60 or (self.today - date.fromisoformat(last)).days > STALE_DAYS: self.fits[code] = None
            else:
                ix = {t: i for i, t in enumerate(sorted({m[1] for m in rows} | {m[2] for m in rows}))}; h, a = (np.array([ix[m[k]] for m in rows]) for k in (1, 2)); y = [np.array([m[g] if m[x] is None else MIX * m[x] + (1 - MIX) * m[g] for m in rows], float) for g, x in ((3, 5), (4, 6))]
                age = np.array([(self.today - date.fromisoformat(m[0])).days for m in rows]); recent = [m for m in rows if (self.today - date.fromisoformat(m[0])).days <= 200]; played = {t: sum(t in (m[1], m[2]) for m in recent) for t in ix}
                w = .5 ** (age / HALF); f = fit(h, a, *y, w, len(ix), self.ridge)
                f.chances = fit(h, a, *(np.array([m[g] if m[x] is None else m[x] for m in rows], float) for g, x in ((3, 5), (4, 6))), w, len(ix), self.ridge)      # shot quality alone, to show what finishing adds
                self.fits[code] = (f, ix, played)
        return self.fits[code]

    def club(self, code: str, team: dict) -> str | None:
        i = str(team.get("team_id") or ""); names = self.store["leagues"].get(code, {}).get("names", {}); known = self.store.get("clubs", {}).get(i)
        return known if known in names else same_club([team.get("name"), team.get("short_name")], names)

    def reasons(self, code: str, home: dict, away: dict) -> dict | None:
        """What moves our margin off level and our total off an average match, in goals: each club's attack and defence by the chances they make
        and allow, then its finishing and its goalkeeping (goals against what those chances were worth), then playing at home. Each is its
        average effect over every order of adding them."""
        import how
        got = self._league(code); h, a = self.club(code, home), self.club(code, away)
        if not got or h not in got[1] or a not in got[1]: return None
        f, ix, _ = got; c = f.chances; i, j = ix[h], ix[a]; cap = lambda v, l: min(max(math.exp(v), l[0]), l[1])
        parts = {"attack_home": (c.attack[i], 0), "defense_home": (0, -c.defence[i]), "attack_away": (0, c.attack[j]), "defense_away": (-c.defence[j], 0),
                 "finishing_home": (f.attack[i] - c.attack[i], 0), "saves_home": (0, c.defence[i] - f.defence[i]), "finishing_away": (0, f.attack[j] - c.attack[j]), "saves_away": (c.defence[j] - f.defence[j], 0), "home": (f.home, 0)}
        goals = lambda on: (cap(f.level + sum(parts[k][0] for k in on), LIMITS[0]), cap(f.level + sum(parts[k][1] for k in on), LIMITS[1]))
        base, pieces = how.fair(lambda on: (lambda x: x[0] - x[1])(goals(on)), list(parts)); start, total = how.fair(lambda on: sum(goals(on)), list(parts))
        return {"margin": pieces + [("other", base)], "start": start, "total": total}

    def versus(self, code: str, home: dict, away: dict) -> dict | None:
        """Strength against weakness for the Matchup tab: this season's matches, plus the ratings behind our number."""
        import matchup
        got = self._league(code); h, a = self.club(code, home), self.club(code, away)
        if not got or h not in got[1] or a not in got[1]: return None
        f, ix, played = got; now = [t for t in ix if played[t] >= 3]; S = {t: dict(n=0, xf=0., xa=0., gf=0, ga=0, clean=0, blank=0, form=[], hp=[], ap=[]) for t in now}
        for d, x, y, gx, gy, ex, ey in sorted(m for m in self.store["leagues"][code]["matches"].values() if m[0] < self.today.isoformat() and (self.today - date.fromisoformat(m[0])).days <= 200):
            for t, gf, ga, xf, xa, side in ((x, gx, gy, ex, ey, "hp"), (y, gy, gx, ey, ex, "ap")):
                if t not in S: continue
                s = S[t]; s["n"] += 1; s["gf"] += gf; s["ga"] += ga; s["xf"] += gf if xf is None else xf; s["xa"] += ga if xa is None else xa; s["clean"] += ga == 0; s["blank"] += gf == 0; s["form"].append("W" if gf > ga else "L" if gf < ga else "D"); s[side].append(3 if gf > ga else int(gf == ga))
        per = lambda k: {t: s[k] / s["n"] for t, s in S.items() if s["n"]}; two = lambda v: f"{v:.2f}"; ppg = lambda k: {t: sum(s[k]) / len(s[k]) for t, s in S.items() if s[k]}
        m = matchup.build(h, a, [("Overall, adjusted for opponents", {t: f.attack[ix[t]] for t in now}, {t: f.defence[ix[t]] for t in now}, True, True), ("Chances", per("xf"), per("xa")), ("Goals", per("gf"), per("ga"))],
                          [("Expected goals a match", per("xf"), True, two), ("Expected goals allowed", per("xa"), False, two), ("Goals a match", per("gf"), True, two), ("Goals allowed", per("ga"), False, two), ("Clean sheets", per("clean"), True, lambda v: f"{v:.0%}"), ("Failed to score", per("blank"), False, lambda v: f"{v:.0%}")], "Expected goals rate each shot by how often shots like it go in. This season only.")
        if m:
            m["more"].insert(0, ["Last 5, newest last", "".join(S[a]["form"][-5:]), None, "".join(S[h]["form"][-5:]), None]); road, own = ppg("ap"), ppg("hp")
            if a in road and h in own: m["more"].insert(1, ["Points a match: away against home", two(road[a]), None, two(own[h]), None])
        return m

    def expect(self, code: str, home: dict, away: dict, explain: bool = True) -> dict | None:
        """Expected goals for each side, and how much of the margin is home advantage. None when we can't rate both clubs."""
        got = self._league(code)
        if not got: return None
        f, ix, played = got; h, a = self.club(code, home), self.club(code, away)
        if h == a or h not in ix or a not in ix or min(played[h], played[a]) < MIN_GAMES: return None
        cap = lambda v: [float(np.clip(x, *l)) for x, l in zip(v, LIMITS)]; lh, la = cap(f(ix[h], ix[a])); nh, na = cap(f(ix[h], ix[a], 0.))
        return {"home": lh, "away": la, "home_edge": (lh - la) - (nh - na), "reasons": self.reasons(code, home, away) if explain else None}
