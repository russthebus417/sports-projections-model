"""How a published margin was reached: pieces in points for the home team that add up to it exactly.

Each sport's own model leaves its pieces in adjustments["how"]; combine() mixes in the scores-only Elo at the published weights."""
from __future__ import annotations


def names(details: list[dict], least: float = 0.3, most: int = 3) -> list[str]:
    """The listed players who move the number most."""
    rows = sorted((d for d in details or [] if d.get("position") != "QB" and (d.get("applied_pts") or 0) >= least), key=lambda d: -d["applied_pts"])
    return [f"{d['player']}{'' if (d.get('miss_prob') or 0) >= .75 else ' (may play)'}" for d in rows[:most]]


def finish(pieces: list[tuple[str, float]], final: float, notes: dict | None = None) -> dict:
    total: dict[str, float] = {}
    for key, value in pieces:
        total[key] = total.get(key, 0.0) + float(value)
    rounded = {k: round(v, 2) for k, v in total.items()}
    rounded["other"] = round(final - sum(v for k, v in rounded.items() if k != "other"), 2)
    return {"margin_home": round(final, 2), "pieces": [[k, v] for k, v in sorted(rounded.items(), key=lambda x: -abs(x[1])) if v], "notes": notes or {}}


def settle(how: dict, final: float) -> dict:
    """The last step (hockey's and baseball's simulated games) can shift the margin a little after the pieces are added up."""
    if abs(final - how["margin_home"]) < 0.005 and abs(sum(v for _, v in how["pieces"]) - final) < 0.005:
        return how
    return finish([(k, v) for k, v in how["pieces"] if k != "other"], final, how["notes"])


def combine(how: dict, weight: float, elo: dict, per_unit: float, qb: float, final: float) -> dict:
    ratings = (elo["elo_home"] - elo["elo_away"]) / per_unit
    pieces = [(k, weight * v) for k, v in how["pieces"]] + [("team", (1 - weight) * ratings), ("home", (1 - weight) * (elo["elo_diff"] / per_unit - ratings)), ("qb", (1 - weight) * qb)]
    return finish(pieces, final, how.get("notes"))
