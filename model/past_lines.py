"""What the books' closing lines for each team's EARLIER games say about our number. The line of the game being forecast is never used.

For every finished game we keep how far the closing line sat from our own number. If the books keep rating a team higher than we do,
we go most of the way with them (TEAM). Few games means a small change. Tests: model/research/fixes.py, past_lines5.py, past_lines4.py (README has results).

    python past_lines.py --dashboard dashboard.json --ledger past_lines.json      saves today's games before they start
"""
from __future__ import annotations
import argparse, json, math, os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import numpy as np

SEED = Path(__file__).with_name("models") / "past_lines_seed.json"      # this season's games from before the live record began
# half: days until a game counts half. The pull towards no change and the share taken are the same everywhere.
HALF = {"nba": 15., "nhl": 15., "mlb": 15., "nfl": 30., "ncaaf": 30., "ncaab": 30.}
PULL, SHARE, MIN_GAMES = 1., .5, 60
# SHARE is for what is off across the whole league. A gap that belongs to a team lasts, so more of it is taken: these came closest to the next closing line on the older
# half of games, and beat half of the way on the newer half, both against the close and the result. NHL totals did better at half; MLB winners were about even.
TEAM = {"nba": (.8, .8), "nfl": (.8, .8), "ncaaf": (.8, .8), "ncaab": (.8, .8), "nhl": (.65, .5), "mlb": (.65, .8)}      # (margin or winner, total)
KEEP = {"nfl": 400, "ncaaf": 150}      # days; the others start each season fresh
CAP = {"nba": (6., 10.), "nhl": (.8, 1.2), "mlb": (1., 1.5), "nfl": (6., 6.), "ncaaf": (12., 10.), "ncaab": (8., 12.)}      # a bad line must never run away with a game
WINNER = {"nhl", "mlb"}       # one-goal and one-run sports are compared by win chance, not by the spread
VERSION = "past_lines_v2"
# Win chances that ran too close to 50-50 (model/research/underdogs2.py). NHL and MLB: log odds times this, which moves the score too.
# NBA and NFL: spreads were right on average, but the same spread should mean a slightly higher win chance.
STRETCH = {"nhl": 1.2, "mlb": 1.15}
SURER = {"nba": 1.2, "nfl": 1.05}
finite = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
logit = lambda p: math.log(p / (1 - p))
expit = lambda x: 1 / (1 + math.exp(-x))
_rows: list | None = None


def seed() -> list:
    """[sport, id, day, home, away, margin gap, total gap, win-chance gap (log odds)]: closing line minus our number."""
    try: return json.loads(SEED.read_text())
    except (OSError, ValueError): return []


def load(path: str | Path | None = None) -> list:
    path = path or os.environ.get("PAST_LINES"); saved = {}
    if path:
        try: saved = json.loads(Path(path).read_text()).get("games") or {}
        except (OSError, ValueError, AttributeError): pass
    have = {(k.split(":")[0], v[0], v[1], v[2]) for k, v in saved.items()}
    return [r for r in seed() if (r[0], r[2], r[3], r[4]) not in have] + [[k.split(":")[0], k, *v] for k, v in saved.items()]


def rate(rows: list, sport: str, day: str, home: str, away: str, col: int, sign: int, neutral: bool = False, shares: tuple[float, float] = (1., 1.)) -> float:
    """Expected gap for this game. col 5 margin, 6 total, 7 win chance. sign -1: home minus away, +1: both teams added. shares: how much of the league-wide and of the team part to take."""
    since = (date.fromisoformat(day) - timedelta(days=KEEP.get(sport, 150))).isoformat()
    rs = [r for r in rows if r[0] == sport and since < r[2] < day and finite(r[col])]
    if len(rs) < MIN_GAMES: return 0.
    ix = {t: i for i, t in enumerate(sorted({r[3] for r in rs} | {r[4] for r in rs}))}; n = len(ix); d0 = date.fromisoformat(day)
    h, a = np.array([ix[r[3]] for r in rs]), np.array([ix[r[4]] for r in rs]); w = np.array([.5 ** ((d0 - date.fromisoformat(r[2])).days / HALF[sport]) for r in rs]); y = np.array([float(r[col]) for r in rs])
    mu = float(np.average(y, weights=w)); r = w * (y - mu); M = np.eye(n) * PULL
    np.add.at(M, (h, h), w); np.add.at(M, (a, a), w); np.add.at(M, (h, a), sign * w); np.add.at(M, (a, h), sign * w)
    s = np.linalg.solve(M, np.bincount(h, r, n) + sign * np.bincount(a, r, n)); g = lambda t: float(s[ix[t]]) if t in ix else 0.
    return shares[0] * (0. if neutral and sign < 0 else mu) + shares[1] * (g(home) + sign * g(away))


def expect(sport: str, day: str, home, away, neutral: bool = False, rows: list | None = None) -> dict | None:
    """How much to move our margin (or win chance, in log odds) and total. None when there is nothing to go on."""
    global _rows
    import config
    if config.standalone_predictions(): return None
    if sport not in HALF: return None
    if rows is None:
        if _rows is None: _rows = load()
        rows = _rows
    home, away = str(home), str(away); (cm, ct) = CAP[sport]; tm, tt = TEAM[sport]; clip = lambda v, c: max(-c, min(c, v)); out = {}
    if sport in WINNER: out["win"] = round(clip(rate(rows, sport, day, home, away, 7, -1, neutral, (SHARE, tm)), .8), 4)
    else: out["margin"] = round(clip(rate(rows, sport, day, home, away, 5, -1, neutral, (SHARE, tm)), cm), 3)
    out["total"] = round(clip(rate(rows, sport, day, home, away, 6, 1, False, (SHARE, tt)), ct), 3)
    return out if any(out.values()) else None


def text(value: float, home: str, away: str, total: float = 0.) -> str:
    """One plain sentence for the margin and one for the total."""
    out = [f"The books' lines for these teams' earlier games rated {home if value > 0 else away} higher than we did"] if abs(value) >= .02 else []
    if abs(total) >= .05: out.append(("their" if out else "The books'") + f" totals for these teams ran {'higher' if total > 0 else 'lower'} than ours")
    return ", and ".join(out) + ". We moved most of the way towards them." if out else "The books' lines for these teams' earlier games were close to our numbers."


def apply(sport: str, proj, move: dict | None, home: str, away: str) -> None:
    """Move a pro game's number, keep its parts adding up, and note what was done."""
    if not proj.is_ready or not (move or sport in STRETCH): return
    move = move or {"win": 0., "total": 0.}
    from models.distributions import game_pmfs
    m, t = float(proj.proj_margin_home), float(proj.proj_total); p = min(max(float(proj.home_win_prob if proj.home_win_prob is not None else .5), .01), .99)
    chance = lambda x: min(max(float(game_pmfs(sport, x, t)["ml_home"]), .005), .995)
    step = {"nba": 1., "nfl": 1.}.get(sport, .1); slope = max((logit(chance(m + step)) - logit(chance(m - step))) / (2 * step), 1e-3)
    dl = max(-CAP[sport][0], min(CAP[sport][0], move["win"] / slope if "win" in move else move["margin"])); ds = (STRETCH.get(sport, 1.) - 1) * (logit(p) + dl * slope) / slope      # past lines, then the stretch
    ds = max(-.6, min(.6, ds)); dm = dl + ds; dt = move["total"]
    dt = max(dt, abs(m + dm) + .5 - t)      # never a negative score
    proj.proj_margin_home, proj.proj_total = round(m + dm, 2), round(t + dt, 2); proj.home_win_prob = round(expit(logit(p) + dm * slope), 4)
    proj.proj_home_score, proj.proj_away_score = round((t + dt + m + dm) / 2, 2), round((t + dt - m - dm) / 2, 2)
    proj.adjustments = dict(proj.adjustments or {}); proj.adjustments["past_lines"] = {"version": VERSION, "margin": round(dm, 3), "total": round(dt, 3), "win": round(dm * slope, 4)}
    import how
    for k in ("how_final", "how"):
        x = proj.adjustments.get(k)
        if x: proj.adjustments[k] = explain(x, dl, dt, home, away, how, ds); break


def nudge(sport: str, proj, dm: float, key: str, said: str) -> None:
    """Move the margin and win chance by a tested amount, and add it to the breakdown."""
    from models.distributions import game_pmfs
    import how
    m, t = float(proj.proj_margin_home), float(proj.proj_total); p = min(max(float(proj.home_win_prob if proj.home_win_prob is not None else .5), .01), .99); chance = lambda x: min(max(float(game_pmfs(sport, x, t)["ml_home"]), .005), .995)
    proj.proj_margin_home = round(m + dm, 2); proj.home_win_prob = round(expit(logit(p) + logit(chance(m + dm)) - logit(chance(m))), 4); proj.proj_home_score, proj.proj_away_score = round((t + m + dm) / 2, 2), round((t - m - dm) / 2, 2)
    for k in ("how_final", "how"):
        x = proj.adjustments.get(k)
        if x:
            notes = {**(x.get("notes") or {}), key: {"text": said}}
            proj.adjustments[k] = {**x, **how.finish([q for q in x["pieces"] if q[0] != "other"] + [(key, dm)], x["margin_home"] + dm, notes)} if "margin_home" in x else {**x, "pieces": list(x["pieces"]) + [(key, dm)], "notes": notes}
            break


def surer(sport: str, proj) -> None:
    """NBA and NFL, after the simulated games: the win chance alone, so spreads and totals stay as they are."""
    k = SURER.get(sport); p = proj.home_win_prob
    if not k or p is None or not 0 < p < 1: return
    up = lambda v: round(expit(k * logit(min(max(float(v), .001), .999))), 4); proj.home_win_prob = up(p); u = getattr(proj, "uncertainty", None) or {}
    if u.get("home_win_prob_ci80"): u["home_win_prob_ci80"] = [up(v) for v in u["home_win_prob_ci80"]]


def explain(x: dict, dm: float, dt: float, home: str, away: str, how, ds: float = 0.) -> dict:
    new = ([("pastlines", dm)] if dm or dt else []) + ([("stretch", ds)] if ds else []); notes = {**(x.get("notes") or {}), **({"pastlines": {"text": text(dm, home, away, dt)}} if dm or dt else {})}
    out = {**x, **how.finish([p for p in x["pieces"] if p[0] != "other"] + new, x["margin_home"] + dm + ds, notes)} if "margin_home" in x else {**x, "pieces": list(x["pieces"]) + new, "notes": notes}
    q = x.get("total")
    if q: out["total"] = how.finish_total(q["start"], [p for p in q["pieces"] if p[0] != "other"] + [("pastlines", dt)], q["total"] + dt) if "total" in q else {**q, "pieces": list(q["pieces"]) + [("pastlines", dt)]}
    return out


def own(card: dict, what: str):
    """Our number before past lines, which is what tested rules and this record compare with the books."""
    v = (card.get("proj") or {}).get({"margin": "margin_home", "total": "total", "win": "home_win_prob"}[what]); d = (card.get("past_lines") or {}).get(what) or 0.
    if not finite(v): return None
    return expit(logit(min(max(v, .005), .995)) - d) if what == "win" else v - d


def record(dash: dict, ledger: dict, now: datetime) -> dict:
    games = ledger.setdefault("games", {}); ledger["version"] = VERSION
    for c in dash.get("slate") or []:
        sport = c.get("sport"); start = str(c.get("start_utc") or "").replace("Z", "+00:00"); seen = str(c.get("snapshot_captured_at") or "").replace("Z", "+00:00")
        if sport not in HALF or c.get("carried_snapshot") or not start or not seen: continue
        try: start, seen = datetime.fromisoformat(start), datetime.fromisoformat(seen)
        except ValueError: continue
        if start.tzinfo is None or seen.tzinfo is None or seen >= start or now >= start: continue
        ms = {m.get("market"): m.get("consensus") or {} for m in c.get("markets") or []}; line, total, p = ms.get("spread", {}).get("line"), ms.get("total", {}).get("line"), ms.get("moneyline", {}).get("fair_prob_b"); gap = [None, None, None]
        if finite(line) and own(c, "margin") is not None and sport not in WINNER: gap[0] = round(-line - own(c, "margin"), 2)
        if finite(total) and total > 0 and own(c, "total") is not None: gap[1] = round(total - own(c, "total"), 2)
        if finite(p) and .01 < p < .99 and own(c, "win") is not None and sport in WINNER: gap[2] = round(logit(p) - logit(min(max(own(c, "win"), .005), .995)), 3)
        if any(g is not None for g in gap):
            ids = c.get("team_ids") or {}; team = lambda s: str((ids if sport.startswith("ncaa") else {"home": c["home"].get("abbr"), "away": c["away"].get("abbr")}).get(s))
            if "None" in (team("home"), team("away")): continue
            from zoneinfo import ZoneInfo
            games[f"{sport}:{c['event_id']}"] = [start.astimezone(ZoneInfo("America/New_York")).date().isoformat(), team("home"), team("away"), *gap]
    old = lambda s: (now - timedelta(days=KEEP.get(s, 150))).date().isoformat(); ledger["games"] = {k: v for k, v in games.items() if v[0] > old(k.split(":")[0])}
    return ledger


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--dashboard", type=Path, required=True); ap.add_argument("--ledger", type=Path, required=True); a = ap.parse_args(argv)
    ledger = json.loads(a.ledger.read_text()) if a.ledger.exists() else {}      # an unreadable record stops here and stays as it is
    record(json.loads(a.dashboard.read_text()), ledger, datetime.now(timezone.utc)); a.ledger.write_text(json.dumps(ledger, separators=(",", ":"))); print(f"Past lines: {len(ledger['games'])} games on record")


if __name__ == "__main__": main()
