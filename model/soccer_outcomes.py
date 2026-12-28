"""Three-way forecast scoring, in home/draw/away order.

Half the sum of squared errors is used so Brier loss stays on the same
0–1 scale as binary Brier loss. A draw is never a home or away win.
"""
from datetime import datetime
from functools import lru_cache
import json
import math
from pathlib import Path


def probability(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1


def triplet(home, draw, away=None):
    if not probability(home) or not probability(draw):
        return None
    if away is None:
        away = round(1-home-draw, 10)
    if not probability(away):
        return None
    values = [home, draw, away]
    total = sum(values)
    if abs(total-1) > .001:
        return None
    return [v/total for v in values]


def game_triplets(g):
    p = g.get("proj") or {}
    ml = next((m for m in g.get("markets") or [] if m.get("market") == "moneyline"), {})
    m, c = ml.get("model") or {}, ml.get("consensus") or {}
    def value(k, fallback):
        return m[k] if probability(m.get(k)) else p.get(fallback)
    return (triplet(value("prob_b", "home_win_prob"), value("prob_draw", "draw_prob"), value("prob_a", "away_win_prob")),
            triplet(c.get("fair_prob_b"), c.get("fair_prob_draw"), c.get("fair_prob_a")))


def outcome(h, a):
    return 0 if h > a else 1 if h == a else 2


def pick(p):
    if p is None:
        return None
    maximum = max(p)
    winners = [i for i, v in enumerate(p) if abs(maximum-v) < 1e-9]
    return winners[0] if len(winners) == 1 else None


def loss(p, y):
    return .5 * sum((v - int(i == y))**2 for i, v in enumerate(p))


def blend_triplets(model, market, weight):
    if model is None or market is None or not probability(weight):
        return None
    if weight == 0:
        return market
    if weight == 1:
        return model
    # Geometric pooling, normalized across the three mutually exclusive outcomes.
    vals = [max(m, 1e-6)**weight * max(b, 1e-6)**(1-weight) for m, b in zip(model, market)]
    return [v/sum(vals) for v in vals]


@lru_cache(maxsize=1)
def archive():
    return json.loads(Path(__file__).with_name("soccer_1x2_archive.json").read_text())


def recover(key, timestamp, model_home, market_home):
    """Only enrich an immutable record from the exact published pregame snapshot."""
    try:
        ts = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).isoformat()
    except (AttributeError, ValueError):
        return None
    r = archive().get(key, {}).get(ts)
    if not r or r["model"][0] != model_home or r["market"][0] != market_home:
        return None
    m, b = triplet(*r["model"]), triplet(*r["market"])
    return (m, b) if m and b else None
