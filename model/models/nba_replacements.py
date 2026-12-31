"""Research only: infer replacement rotations from prior comparable team games."""
from __future__ import annotations

import math
from models.nba_lineup import TeamHistory, expected_minutes

VERSION = "nba_replacement_rotation_v1"


def regulation_minutes(game):
    """Normalize complete box scores (including OT) to 240; reject incomplete logs."""
    good = {p: float(m) for p, m in game.items() if math.isfinite(m) and m > 0}
    total = sum(good.values())
    if not 237 <= total <= 340 or any(m > 68 for m in good.values()):
        return {}
    return {p: 240 * m / total for p, m in good.items()}


def replacement_minutes(history: TeamHistory, miss: dict[int, float], baseline=None):
    """Return minutes and evidence; leave incumbent unchanged without enough analogs.

    Only research confirmed absences of established players. All estimates use
    prior team games, never today's actual rotation. Questionable players retain
    the incumbent's estimated minutes, and no inactive/traded player is revived.
    """
    base = dict(expected_minutes(history, miss) if baseline is None else baseline)
    fallback = (base, {"analog_games": 0, "effective_games": 0., "weight": 0.})
    if not base or not 239 <= sum(base.values()) <= 241:
        return fallback
    recent = history.minutes[-24:]
    outs = {p for p, prob in miss.items() if prob >= 1.}
    key = set()
    for p in outs:
        played = [g[p] for g in recent if p in g and g[p] > 0]
        if len(played) >= 3 and sum(played) / len(played) >= 15:
            key.add(p)
    if not key:
        return fallback
    active = {p for p, m in base.items() if m > 0 and p not in outs}
    fixed = {p for p in active if 0 < miss.get(p, 0.) < 1}
    free = active - fixed
    remaining = sum(base[p] for p in free)
    if remaining <= 0 or not free:
        return fallback

    top = sorted(free, key=lambda p: (-base[p], p))[:8]
    sums = dict.fromkeys(free, 0.)
    weights = []
    for age, game in enumerate(reversed(recent)):
        g = regulation_minutes(game)
        if not g or any(g.get(p, 0.) > 0 for p in outs):
            continue
        if sum(g.get(p, 0.) for p in active) < .9 * 240:
            continue
        total = sum(g.get(p, 0.) for p in free)
        if total < 30:
            continue
        # Favor analogs where the other core players actually played, and
        # recent games, without trying to infer which unknown absences are injuries.
        absent = sum(base[p] for p in top if g.get(p, 0.) < 5)
        w = .5 ** (age / 10 + absent / 32)
        for p in free:
            sums[p] += w * g.get(p, 0.) / total * remaining
        weights.append(w)
    if len(weights) < 2:
        return fallback
    total_w = sum(weights)
    ess = total_w ** 2 / sum(w*w for w in weights)
    if ess < 1.75:
        return fallback
    # Fixed shrinkage, not tuned to holdout outcomes.
    blend = min(.65, ess / (ess + 5))
    target = {p: (1-blend)*base[p] + blend*sums[p]/total_w for p in free}
    # Abandon pathological cases instead of inventing extra minutes.
    if any(m > 48 or m < 0 for m in target.values()):
        return fallback
    answer = {**base, **target}
    return answer, {"analog_games": len(weights), "effective_games": round(ess, 3), "weight": round(blend, 3)}
