"""Research-only comparison with a big line move when our number has stayed near the old line.

Tested in research/catch_up.py (Dec 28, 2026) on 2023-26 games. "Behind" = the line moved at least MOVE points since it opened and our number
still sits more than half that move away. In those games, on seasons not used to choose it, moving 75% of the way cut our average miss by
about 1.5 points in college football, 1.4 in the NFL (small sample), 1.2 in the NBA and 0.9 in college basketball. Totals: 1.3, 1.2 and 1.3 for
college football, the NFL and college basketball; the NBA's gain was not clear enough, so its totals are left alone.

Runs on the finished dashboard AFTER the forecast ledgers. The live projection and probabilities stay independent.
The former market-following result is computed on a copy, for comparison only. undo() restores old carried cards
that used the former live adjustment. Movement is not evidence of a news event.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import forecast_tracker
import how

SHARE = 0.75
MOVE = {"nfl": {"spread": 2.5, "total": 3.0}, "nba": {"spread": 3.0}, "ncaaf": {"spread": 3.0, "total": 3.5}, "ncaab": {"spread": 3.0, "total": 4.0}}
SD = {"nfl": (13.2, 13.4), "nba": (14.0, 19.0), "ncaaf": (16.0, 16.0), "ncaab": (12.0, 18.0)}      # when a card carries no range of its own
LAUNCH = datetime(2026, 12, 28, 21, 30, tzinfo=timezone.utc)      # games before this keep the number we showed at the time
KEEP = ("proj", "how", "uncertainty", "drivers", "scenarios", "forecast_comparison")

finite = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
clip = lambda v: min(1.0, max(0.0, v))
phi = lambda z: min(1 - 1e-9, max(1e-9, 0.5 * (1 + math.erf(z / math.sqrt(2)))))
logit = lambda p: math.log(p / (1 - p))


def pull(sport: str, market: str, ours, opened, line) -> float:
    """Points to add to our margin or total (all three on that same scale). Every game that met the tested rule gets the full pull; it fades out over the point below the cutoff, so a line that hovers there can't make our number jump."""
    least = MOVE.get(sport, {}).get(market)
    if least is None or not all(finite(v) for v in (ours, opened, line)):
        return 0.0
    move = line - opened; gap = (line - ours) * (1 if move > 0 else -1)
    if not least - 1 < abs(move) <= 25 or gap <= 0: return 0.0
    ease = clip(abs(move) - least + 1) * clip((gap / abs(move) - 0.25) / 0.25)
    add = round(math.copysign(SHARE * ease * gap, move), 2)
    return add if abs(add) >= 0.1 else 0.0


def _spread(u, name, default):
    q = (u or {}).get(name) or {}
    return max(1.0, (q["q95"] - q["q05"]) / 3.29) if finite(q.get("q95")) and finite(q.get("q05")) else default


def _nudge(p, before: float, after: float):
    """Move a probability by what the same shift does to a normal curve, keeping whatever else went into it."""
    if not finite(p) or not 0 < p < 1: return p
    x = logit(p) + logit(phi(after)) - logit(phi(before))
    return round(min(0.999, max(0.001, 1 / (1 + math.exp(-x)))), 4)


def undo(card: dict) -> dict:
    saved = (card.get("proj") or {}).get("before_line")
    if isinstance(saved, dict) and isinstance(saved.get("proj"), dict):
        for k in KEEP:
            if k in saved: card[k] = copy.deepcopy(saved[k])
            else: card.pop(k, None)
        for m in card.get("markets") or []:
            if m.get("market") in saved.get("model", {}): m["model"] = copy.deepcopy(saved["model"][m["market"]])
    return card


def apply(card: dict) -> bool:
    """Historical market-following experiment. Only call on a research copy in production."""
    undo(card); sport, p, mv = card.get("sport"), card.get("proj") or {}, card.get("movement") or {}
    try: start = datetime.fromisoformat(str(card.get("start_utc")).replace("Z", "+00:00"))
    except ValueError: return False
    if sport not in MOVE or start < LAUNCH or not finite(p.get("margin_home")): return False
    ms = {m.get("market"): m for m in card.get("markets") or []}; line = lambda k: ((ms.get(k) or {}).get("consensus") or {}).get("line")
    sp, op = line("spread"), mv.get("spread_open"); m0, t0 = p["margin_home"], p.get("total")
    dm = pull(sport, "spread", m0, -op, -sp) if finite(sp) and finite(op) else 0.0
    dt = pull(sport, "total", t0, mv.get("total_open"), line("total"))
    if not dm and not dt: return False
    saved = {k: copy.deepcopy(card[k]) for k in KEEP if k in card}
    saved["model"] = {k: copy.deepcopy(m["model"]) for k, m in ms.items() if m.get("model")}
    m1, t1 = round(m0 + dm, 2), round(t0 + dt, 2) if finite(t0) else t0
    sm, st = _spread(card.get("uncertainty"), "margin_home", SD[sport][0]), _spread(card.get("uncertainty"), "total", SD[sport][1])
    win = lambda v: _nudge(v, m0 / sm, m1 / sm)
    p = {**p, "margin_home": m1, "total": t1, "home_win_prob": win(p.get("home_win_prob"))}
    if "home_score" in p and finite(t1): p.update(home_score=round((t1 + m1) / 2, 2), away_score=round((t1 - m1) / 2, 2))
    for k, m in ms.items():
        x = m.get("model")
        if not x: continue
        if k == "moneyline": b, value, own = win(x.get("prob_b")), p["home_win_prob"], None
        elif k == "spread": b, value, own = (_nudge(x.get("prob_b"), (m0 + sp) / sm, (m1 + sp) / sm) if finite(sp) else x.get("prob_b")), m1, round(-m1, 2)
        else:
            sign = -1 if card.get("total_probability_order") == "over_under" else 1; tl = line("total")      # is prob_b the over or the under?
            b, value, own = (_nudge(x.get("prob_b"), sign * (t0 - tl) / st, sign * (t1 - tl) / st) if finite(tl) and finite(t0) else x.get("prob_b")), t1, t1
        m["model"] = {**x, "line": own if k != "moneyline" else x.get("line"), "prob_b": b, "prob_a": round(1 - b, 4) if finite(b) else x.get("prob_a"), "proj_value": value}
    u = card.get("uncertainty")
    if isinstance(u, dict):
        card["uncertainty"] = {**u, **{k: {q: round(v + d, 1) if finite(v) else v for q, v in u[k].items()} for k, d in (("margin_home", dm), ("total", dt)) if isinstance(u.get(k), dict)}}
        if dm and "home_win_prob_ci80" in u: card["uncertainty"]["home_win_prob_ci80"] = None
    home, away = ((card.get(s) or {}).get("short") or (card.get(s) or {}).get("name") or (card.get(s) or {}).get("abbr") for s in ("home", "away")); say = []
    if dm: say.append(f"The spread has moved {abs(sp - op):g} points toward {home if dm > 0 else away} since it opened, so we moved our number {abs(dm):.1f} that way.")
    if dt: say.append(f"The total has moved {abs(line('total') - mv['total_open']):g} points {'up' if dt > 0 else 'down'} since it opened, so we moved our number {abs(dt):.1f} that way.")
    if isinstance(card.get("drivers"), list): card["drivers"] = say + card["drivers"]
    h = card.get("how")
    if isinstance(h, dict) and isinstance(h.get("pieces"), list):
        t = h.get("total"); h = {**h, "margin_home": m1, "pieces": how._gather([(k, v) for k, v in h["pieces"]] + [("line_move", dm)], m1), "notes": {**(h.get("notes") or {}), "line_move": {"text": " ".join(say)}}}
        if isinstance(t, dict) and isinstance(t.get("pieces"), list): h["total"] = how.finish_total(t["start"], [(k, v) for k, v in t["pieces"] if k != "other"] + [("line_move", dt)], t1)
        card["how"] = h
    if card.get("scenarios"):
        rows = copy.deepcopy(card["scenarios"])
        for s in rows:
            for side in ("plays", "out"):
                x = s.get(side)
                if not isinstance(x, dict): continue
                a = x.get("proj_margin_home")
                if finite(a): x["home_win_prob"] = _nudge(x.get("home_win_prob"), a / sm, (a + dm) / sm); x["proj_margin_home"] = round(a + dm, 2)
                if finite(x.get("proj_total")): x["proj_total"] = round(x["proj_total"] + dt, 2)
        card["scenarios"] = rows
    card["proj"] = p
    if "forecast_comparison" in card: card["forecast_comparison"] = forecast_tracker.comparison(card)
    card["proj"] = {**p, "before_line": saved, "line_pull": {"margin": dm, "total": dt}}
    return True


def research(card: dict, now: datetime) -> bool:
    """Attach a counterfactual, never a new production forecast or play."""
    card.pop("market_follow_research", None)
    # Do not change completed/historical cards. A carried pregame legacy card
    # is restored before any new research is computed.
    try:
        start = datetime.fromisoformat(str(card.get("start_utc")).replace("Z", "+00:00"))
    except ValueError:
        return False
    if not start.tzinfo or start <= now or card.get("result") or card.get("game_state") not in (None, "pre"):
        return False
    if str(card.get("status") or "").upper() not in ("", "PRE", "STATUS_PRE", "SCHEDULED", "STATUS_SCHEDULED", "PREGAME", "PRE-GAME", "PRE GAME", "STATUS_PRE_GAME", "STATUS_PREGAME"):
        return False
    undo(card)
    if card.get("carried_snapshot"): return False
    m = {x.get("market"): x for x in card.get("markets") or []}
    contender = copy.deepcopy(card)
    # Never test an explicitly stale line.
    for x in contender.get("markets") or []:
        if x.get("stale") or (x.get("consensus") or {}).get("stale"):
            x["consensus"] = {}
    if not apply(contender): return False
    p, q = card["proj"], contender["proj"]
    moves = q["line_pull"]
    metrics = {}
    for market, key, delta_key in (("spread", "margin_home", "margin"), ("total", "total", "total")):
        if not moves[delta_key]: continue
        line = (m[market].get("consensus") or {}).get("line")
        opened = (card.get("movement") or {}).get(market+"_open")
        metrics[market] = {"independent": p[key], "challenger": q[key], "delta": moves[delta_key],
                           "market_line": line, "opening_line": opened}
    card["market_follow_research"] = {"version": 1, "research_only": True, "verified_news": False,
                                      "method": "historical_market_following", "metrics": metrics}
    return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("files", nargs="+"); ap.add_argument("--undo", action="store_true"); a = ap.parse_args()
    for f in map(Path, a.files):
        if not f.exists(): continue
        d = json.loads(f.read_text(encoding="utf-8")); n = 0; now = datetime.now(timezone.utc)
        for g in [x for k in ("slate", "games", "recent") for x in (d.get(k) if isinstance(d.get(k), list) else [])]:
            before = copy.deepcopy(g)
            try:
                if a.undo:
                    n += "before_line" in (g.get("proj") or {}); undo(g); g.pop("market_follow_research", None)
                else: n += research(g, now)
            except Exception as e:      # one odd card must not cost the rest
                g.clear(); g.update(before); print(f"WARNING: {g.get('sport')} {g.get('event_id')}: {e!r}")
        tmp = f.with_name(f.name + ".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); tmp.replace(f)
        print(f"{f.name}: {n} games {'put back' if a.undo else 'with a research-only market comparison'}")


if __name__ == "__main__":
    main()
