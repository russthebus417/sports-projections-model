"""How a published margin and total were reached: pieces that add up to them exactly.

Margin pieces are points toward the home team. Total pieces are points above an average game ("start"). A key ending in _home or _away belongs
to that team. Each sport's own model leaves its pieces in adjustments["how"]; combine() mixes in the scores-only Elo at the published weights."""
from __future__ import annotations

import math

import matchup


def names(details: list[dict], least: float = 0.3, most: int = 3, only=None) -> list[str]:
    """The listed players who move the number most."""
    rows = sorted((d for d in details or [] if d.get("position") != "QB" and (d.get("applied_pts") or 0) >= least and (only is None or d.get("position") in only)), key=lambda d: -d["applied_pts"])
    return [f"{d['player']}{'' if (d.get('miss_prob') or 0) >= .75 else ' (may play)'}" for d in rows[:most]]


def place(values: dict, team, high: bool = True) -> str:
    """'#3 of 30', or nothing when the team can't be ranked."""
    r = matchup.ranks(values, high)
    return f"#{r[team]} of {len(r)}" if team in r else ""


def said(*bits) -> dict:
    """A note from the parts we have: {"text": "3.10 expected goals an hour, #5 of 32."}"""
    text = ", ".join(b for b in bits if b)
    return {"text": text[:1].upper() + text[1:] + "."} if text else {}


def _gather(pieces, final: float) -> list:
    total: dict[str, float] = {}
    for key, value in pieces:
        total[key] = total.get(key, 0.0) + float(value)
    rounded = {k: round(v, 2) for k, v in total.items()}
    rounded["other"] = round(final - sum(v for k, v in rounded.items() if k != "other"), 2)
    return [[k, v] for k, v in sorted(rounded.items(), key=lambda x: -abs(x[1])) if v]


def finish(pieces: list[tuple[str, float]], final: float, notes: dict | None = None) -> dict:
    return {"margin_home": round(final, 2), "pieces": _gather(pieces, final), "notes": notes or {}}


def finish_total(start: float, pieces: list[tuple[str, float]], final: float) -> dict:
    start, final = round(start, 2), round(final, 2)
    return {"total": final, "start": start, "pieces": _gather(pieces, final - start)}


def settle(how: dict, final: float, total: float | None = None) -> dict:
    """The last step (the simulated games) can shift the numbers a little after the pieces are added up."""
    out = how
    if abs(final - how["margin_home"]) >= 0.005 or abs(sum(v for _, v in how["pieces"]) - final) >= 0.005:
        out = {**how, **finish([(k, v) for k, v in how["pieces"] if k != "other"], final, how["notes"])}
    t = how.get("total")
    if t:
        out = {k: v for k, v in out.items() if k != "total"}
        if total is not None: out["total"] = finish_total(t["start"], [(k, v) for k, v in t["pieces"] if k != "other"], total)
    return out


def combine(how: dict, weight: float, elo: dict, per_unit: float, qb: tuple[float, float], final: float, total: tuple[float, float] | None = None, extra=()) -> dict:
    """extra: other pieces Elo was given. total: (this model's share of the total, the published total). qb: Elo's quarterback change for (home, away)."""
    rest, key = 1 - weight, how.get("results", "results")
    pieces = [(k, weight * v) for k, v in how["pieces"]] + [(f"{key}_home", rest * (elo["elo_home"] - 1500) / per_unit), (f"{key}_away", -rest * (elo["elo_away"] - 1500) / per_unit),
              ("home", rest * (elo["elo_diff"] - elo["elo_home"] + elo["elo_away"]) / per_unit), ("qb_home", rest * qb[0]), ("qb_away", -rest * qb[1])] + [(k, rest * v) for k, v in extra]
    out = finish(pieces, final, how.get("notes")); mine, theirs = how.get("total"), elo.get("total_parts")
    if mine and theirs and total:
        w = total[0]
        out["total"] = finish_total(w * mine["start"] + (1 - w) * theirs["start"], [(k, w * v) for k, v in mine["pieces"]] + [(k, (1 - w) * v) for k, v in theirs["pieces"]], total[1])
    return out


def fair(value, keys: list[str]) -> tuple[float, list[tuple[str, float]]]:
    """For models that multiply: value(set of factors switched on) -> number. Returns the number with none on, and each factor's
    average effect over every order of adding them (Shapley). The effects add up to the number with all of them on."""
    n = len(keys); v = [value({k for b, k in enumerate(keys) if s >> b & 1}) for s in range(1 << n)]; bits = [bin(s).count("1") for s in range(1 << n)]
    w = [math.factorial(i) * math.factorial(n - 1 - i) / math.factorial(n) for i in range(n)]
    return v[0], [(k, sum(w[bits[s]] * (v[s | 1 << b] - v[s]) for s in range(1 << n) if not s >> b & 1)) for b, k in enumerate(keys)]
