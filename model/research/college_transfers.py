"""Builds models/college_players.json and tests the roster-based start on seasons the fit never saw.
python -m research.college_transfers 2021 2025 2027   -> fit on seasons 2022..2025, test after that, store last season's players
"""
import json, sys
import numpy as np, pandas as pd
import college_rosters as B
from models import college_rating as C


def main(first, fit_to, last, schedules=None, boxes=None):
    read = (lambda y: pd.read_csv(schedules.format(y), low_memory=False)) if schedules else (lambda y: C.read("ncaab", y))
    g = {y: C.tidy("ncaab", read(y)) for y in range(first, last + 1)}; prior = None; S = {}
    for y, gs in g.items():
        box = B.read_box(y, boxes.format(y) if boxes else None); box["day"] = box["gid"].map(dict(zip(gs["gid"], gs["day"]))); box = box.dropna(subset=["day"])
        r = C.CollegeRating("ncaab", gs, (pd.Timestamp(gs["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), prior)
        S[y] = {"prior": prior, "prev": (prior or {}).get("m"), "end": r.m, "box": box, "last": S[y - 1]["mine"] if y > first else None, "mine": B.players(box, r.m)}; prior = r.state()
    coef = B.fit({y: S[y] for y in range(first + 1, fit_to + 1)}); print("coef", coef)
    for y in range(fit_to - 1, last + 1):
        s = S[y]; res = {}
        for name in ("old", "new"):
            out = []
            for day, k in g[y].groupby("day"):
                b = s["box"][s["box"]["day"] < day]; begin = B.start(B.shares(b, s["last"]), s["prior"], coef) if name == "new" and len(b) else None
                r = C.CollegeRating("ncaab", g[y], day, s["prior"], begin); out.append(pd.DataFrame({"day": day, "e": [h - a - r.predict(i, j, n)[0] for h, a, i, j, n in zip(k["hs"], k["as_"], k["h"], k["a"], k["neutral"])], "own": k["h"].isin(s["prev"]) & k["a"].isin(s["prev"])}))
            o = pd.concat(out); o = o[o["own"]]; f = lambda x: round(float(np.sqrt((x ** 2).mean())), 3); res[name] = (len(o), f(o["e"]), f(o["e"][o["day"] < f"{y}-01-01"]), f(o["e"][o["day"] >= f"{y}-01-01"]))
        print("PROP", y, "fitted on" if y <= fit_to else "unseen", "(games, miss, before New Year, after)", res, flush=True)
    y = last - 1; B.STATE.write_text(json.dumps({"season": y, "coef": coef, "players": S[y]["mine"]}, separators=(",", ":")) + "\n")


if __name__ == "__main__": main(*map(int, sys.argv[1:4]), *sys.argv[4:6])
