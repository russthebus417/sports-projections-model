"""Forward-only probability comparisons. One pregame over per player/stat/game."""
import math
from collections import defaultdict

from models.nba_props import ALPHA, over_chance, prob_over
from props import SOG_MIX

PRIOR = .25
MIN_N, MIN_DAYS = 100, 20


def fit(days, today):
    """Regularized least squares toward a conservative initial weight, by sport/stat."""
    out = {}
    for kind, history in days.items():
        old = [v for day,v in history.items() if day < today]
        n = sum(d["n"] for d in old)
        w = PRIOR
        if n >= MIN_N and len(old) >= MIN_DAYS:
            # One unit of prior information equals 100 observations with a 10-point gap.
            w = (PRIOR + sum(d["xy"] for d in old)) / (1 + sum(d["xx"] for d in old))
        out[kind] = max(0., min(1., w))
    return out


def probabilities(sport, stat, m, alpha):
    mu, market, line = m.get("proj"), m.get("p_over"), m.get("line")
    if not mu or not market or not 0 < market < 1 or line is None or m.get("n",0) < 2:
        return None
    if sport == "nba" and stat in ALPHA:
        raw = over_chance(stat, m.get("own",mu), line)
        return raw, raw
    if sport == "nhl" and stat == "sog":
        raw = max(.01,min(.99,prob_over(mu,alpha[(sport,stat)],line)))
        logit = lambda x: math.log(x/(1-x))
        z = SOG_MIX[0] + SOG_MIX[1]*logit(max(.01,min(.99,market))) + SOG_MIX[2]*logit(raw)
        return raw, 1/(1+math.exp(-z))


def observe(game, sport, players, at, weights, alpha):
    for name, player in players.items():
        for stat,m in player["stats"].items():
            k = name+":"+stat
            if k in game["sample"]:
                continue
            pair = probabilities(sport,stat,m,alpha)
            if not pair:
                continue
            raw, current = pair
            kind = sport+":"+stat
            game["sample"][k] = dict(player=name, stat=stat, kind=kind, at=at, line=m["line"],
                                     raw=raw, current=current, market=m["p_over"], weight=weights.get(kind,PRIOR))


def settle(days, game, final):
    for x in game["sample"].values():
        box = final.get(x["player"])
        actual = box.get(x["stat"]) if isinstance(box,dict) else None
        if actual is None or actual == x["line"]:
            continue   # probabilities here are conditional on no push
        y = int(actual > x["line"])
        day = days.setdefault(x["kind"],{}).setdefault(game["day"],
            dict(n=0,xx=0.,xy=0.,brier={},loss={},bins={}))
        market = x["market"]
        gap = x["raw"]-market
        day["xx"] += gap*gap
        day["xy"] += gap*(y-market)
        day["n"] += 1
        forecasts = dict(market=market, current=x["current"], independent=x["raw"], adjusted=market+x["weight"]*gap,
                         quarter=market+.25*gap, half=market+.5*gap, three_quarters=market+.75*gap)
        for label,p in forecasts.items():
            day["brier"][label] = day["brier"].get(label,0.) + (y-p)**2
            day["loss"][label] = day["loss"].get(label,0.) - math.log(max(1e-9,p if y else 1-p))
        p = forecasts["adjusted"]
        bucket = str(min(95,math.floor(p*20)*5))
        b = day["bins"].setdefault(bucket,dict(n=0,expected=0.,hits=0))
        b["n"] += 1
        b["expected"] += p
        b["hits"] += y


def interval(blocks, total):
    """Approximate 95% interval with each game day treated as one cluster."""
    n, k = sum(b["n"] for b in blocks), len(blocks)
    avg = sum(total(b) for b in blocks)/n
    if k < MIN_DAYS:
        return None
    radius = 1.96*math.sqrt(k/(k-1)*sum((total(b)-b["n"]*avg)**2 for b in blocks))/n
    return [avg-radius,avg+radius]


def report(days, weights):
    out = {}
    for kind,history in days.items():
        blocks = list(history.values())
        n = sum(d["n"] for d in blocks)
        result = dict(n=n,days=len(blocks),weight=weights.get(kind,PRIOR),bins={})
        for score in ("brier","loss"):
            result[score] = {label:sum(d[score][label] for d in blocks)/n for label in blocks[0][score]}
        result["brier_difference_range"] = interval(blocks,lambda d:d["brier"]["adjusted"]-d["brier"]["market"])
        bins = defaultdict(list)
        for d in blocks:
            for bucket,b in d["bins"].items():
                bins[bucket].append(b)
        for bucket,parts in bins.items():
            count = sum(b["n"] for b in parts)
            result["bins"][bucket] = dict(n=count,days=len(parts),forecast=sum(b["expected"] for b in parts)/count,
                actual=sum(b["hits"] for b in parts)/count,actual_range=interval(parts,lambda b:b["hits"]))
        out[kind] = result
    return out
