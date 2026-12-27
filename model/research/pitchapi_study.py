"""Does PitchAPI's shot-level xG beat our live soccer model? Research only. Needs PITCHAPI_API_KEY; the key is never printed or saved."""
from __future__ import annotations
import argparse, json, math, os, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import numpy as np, pandas as pd, requests
from research.asa_mls import replay
from research.extended_sports_audit import probability_metrics
from research.pitchapi_probe import BASE, TARGETS, array, k as name, pick_league

KEYS = ["baseline", "goals", "xg", "tandem"]
STORE = Path("research/data/pitchapi_xg.json")
PER_MINUTE, MAX_CALLS = 480, 9000      # the free plan allows 600 a minute and 15,000 a day


class Client:
    def __init__(self, key, session=None, per_minute=PER_MINUTE):
        self.s = session or requests.Session(); self.s.headers["X-API-KEY"] = key; self.gap, self.next, self.calls, self.lock = 60 / per_minute, 0., 0, threading.Lock()

    def get(self, path, params=None):
        for attempt in range(4):
            with self.lock:
                if self.calls >= MAX_CALLS: raise RuntimeError("call budget reached")
                self.calls += 1; now = time.monotonic(); at = max(now, self.next); self.next = at + self.gap
            time.sleep(max(0, at - now)); r = self.s.get(BASE + path, params=params, timeout=30)
            if r.status_code == 200: return r.json()["data"]
            if r.status_code not in (429, 500, 502, 503, 504): raise RuntimeError(f"HTTP {r.status_code}")
            time.sleep(min(60, float(r.headers.get("Retry-After") or 2 ** attempt)))
        raise RuntimeError(f"HTTP {r.status_code}")


def seasons(league, today):
    """The two newest seasons, newest last. Strings such as 2025/2026, or 2026 for calendar-year leagues."""
    found = [str(x.get("name") or x.get("season") or x.get("id")) if isinstance(x, dict) else str(x) for x in league.get("seasons") or []]
    found = sorted(x for x in found if x[:4].isdigit())
    y = today.year if today.month >= 7 else today.year - 1
    return found[-2:] or [f"{y - 1}/{y}", f"{y}/{y + 1}"]


def team_xg(match, payload):
    """[home xG, away xG, extra time?] or None if any shot is missing its value. Own goals aren't chances."""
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


def frame(matches, xg, through):
    rows = []
    for m in matches:
        h, a = (m.get(s) or {} for s in ("home_team", "away_team")); v = xg.get(m.get("id")); day = pd.to_datetime(m.get("time_utc"), utc=True, errors="coerce")
        if m.get("status") != "finished" or m.get("score_home") is None or m.get("score_away") is None or pd.isna(day) or day.date() > through or not h.get("id") or not a.get("id") or (v and v[2]): continue
        rows.append(dict(game_id=m["id"], season_name=m["_season"], day=day.date(), home_team_id=h["id"], away_team_id=a["id"], home_name=h.get("name") or "", away_name=a.get("name") or "", home_score=int(m["score_home"]), away_score=int(m["score_away"]),
                         home_team_xgoals=v[0] if v else np.nan, away_team_xgoals=v[1] if v else np.nan, xg_valid=bool(v)))
    d = pd.DataFrame(rows); return d.drop_duplicates("game_id").sort_values(["day", "game_id"]) if len(d) else d


def compare(rows, base, other, n=2000):
    """How much `other` improves on `base` in squared error, with a 90% range. Matches on one day move together."""
    if not rows: return None
    y = np.eye(3)[[r["actual"] for r in rows]]; e = lambda k: ((np.array([r[k] for r in rows]) - y) ** 2).sum(1); d = pd.DataFrame({"day": [r["day"] for r in rows], "g": e(base) - e(other)}).groupby("day")["g"].agg(["sum", "size"]).values
    pick = np.random.default_rng(0).integers(0, len(d), (n, len(d))); s = d[pick].sum(1); lo, hi = np.percentile(s[:, 0] / s[:, 1], [5, 95]); return {"gain": round(float(d[:, 0].sum() / d[:, 1].sum()), 5), "range90": [round(float(lo), 5), round(float(hi), 5)]}


def study(client, through, store):
    out, every, frames = {}, [], {}
    cats = array(client.get("/leagues"), "leagues"); print("Leagues:", [(c.get("name"), c.get("country_code")) for c in cats])
    for code in TARGETS:
        try:
            lg = pick_league(cats, code)
            if lg is None: out[code] = {"status": "league not found", "similar": [(c.get("name"), c.get("country_code")) for c in cats if name(c.get("name")) in TARGETS[code][0]]}; print(code, out[code]); continue
            ms = []
            for s in seasons(lg, through):
                try: ms += [{**m, "_season": s} for m in array(client.get(f"/leagues/{lg['id']}/matches", {"season": s, "status": "played"}), "matches")]
                except RuntimeError as e: print(code, s, str(e))
            if ms and not out: print("Match fields:", sorted(ms[0]))
            todo = [m for m in ms if m.get("status") == "finished" and m.get("id") and m["id"] not in store]
            def one(m):
                try: return m["id"], team_xg(m, client.get(f"/matches/{m['id']}/shots"))
                except (RuntimeError, requests.RequestException, KeyError, ValueError, TypeError) as e: return m["id"], f"failed {str(e)[:40] if isinstance(e, RuntimeError) else type(e).__name__}"
            with ThreadPoolExecutor(8) as pool:
                why = Counter()
                for i, v in pool.map(one, todo):
                    if isinstance(v, list): store[i] = v
                    else: why[v or "no usable xG"] += 1
            print(code, "still missing", dict(why))
            d = frame(ms, store, through)
            if not len(d): out[code] = {"status": "no finished matches"}; continue
            frames[code] = d; rows = replay(d, through, code=code); every += rows
            cover = {str(s): {"finished": len(k), "with_xg": int(k["xg_valid"].sum())} for s, k in d.groupby("season_name")}
            out[code] = {"status": "tested", "coverage": cover, "latest": str(d["day"].max()), "models": probability_metrics(rows, KEYS), "xg_vs_live": compare(rows, "baseline", "xg"), "mix_vs_live": compare(rows, "baseline", "tandem")}
        except Exception as e: out[code] = {"status": "error", "kind": type(e).__name__}      # one league must not stop the others
        print(code, json.dumps(out[code]), flush=True)
    return {"source": "PitchAPI (https://pitchapi.dev)", "scope": "Each match forecast from earlier days only. Squared error, lower is better. No sportsbook comparison yet.", "through": str(through), "calls": client.calls, "leagues": out,
            "all": probability_metrics(every, KEYS), "xg_vs_live": compare(every, "baseline", "xg"), "mix_vs_live": compare(every, "baseline", "tandem"), "xg_vs_goals": compare(every, "goals", "xg"), "_frames": frames}


def main():
    p = argparse.ArgumentParser(); p.add_argument("--output", type=Path, required=True); a = p.parse_args(); key = os.environ.get("PITCHAPI_API_KEY", "").strip()
    if not key: r = {"status": "not_tested", "reason": "Add the PITCHAPI_API_KEY repository secret first."}
    else:
        store = json.loads(STORE.read_text()) if STORE.exists() else {}
        try:
            r = study(Client(key), date.today(), store); frames = r.pop("_frames")
            from research import soccer_ratings
            r["ratings"] = soccer_ratings.run(frames)
        finally: STORE.parent.mkdir(parents=True, exist_ok=True); STORE.write_text(json.dumps(store))
    a.output.parent.mkdir(parents=True, exist_ok=True); a.output.write_text(json.dumps(r, indent=2) + "\n"); print("RESULT", json.dumps({k: v for k, v in r.items() if k != "leagues"}))


if __name__ == "__main__": main()
