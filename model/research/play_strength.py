"""Do stronger plays pay more? Splits early NBA totals by the size of our gap, and better prices by how much better they are.
NBA and NHL props are split in nba_top_props.py and skill_props_market.py."""
import json, traceback
import numpy as np
from research import early_lines as E
from research import edge_study as S


def early():
    keep = E.report
    def split(rows, cut):
        if rows and rows[0]["kind"] == "pts" and rows[0]["open"] > 150:
            for lab, rs in (("earlier", [r for r in rows if r["date"] < cut]), ("newer", [r for r in rows if r["date"] >= cut])):
                g = np.array([r["ours"] - r["open"] for r in rs]); z = np.array([r["result"] - r["open"] for r in rs]); D = np.array([r["date"] for r in rs])
                pay = np.where(z == 0, 0, np.where(z * g > 0, [E.dec(r["price_h"] if x > 0 else r["price_a"]) - 1 for r, x in zip(rs, g)], -1.0)); mv = np.array([(r["close"] - r["open"]) for r in rs]) * np.sign(g)
                for lo, hi in ((3.65, 4.5), (4.5, 5.5), (5.5, 7), (7, 99)):
                    b = (abs(g) >= lo) & (abs(g) < hi)
                    if b.sum() > 20: print("PROP early", lab, lo, hi, int(b.sum()), "roi", round(float(pay[b].mean()), 4), E.boot(lambda i: pay[b][i].mean(), D[b]), "line gain", round(float(mv[b].mean()), 2), flush=True)
        return keep(rows, cut)
    E.report = split; E.study("nba")


def prices():
    for sp in ("nba", "nhl", "mlb"):
        try: S.price_edges(sp)
        except Exception: print("PROP", sp, traceback.format_exc()[-500:].replace("\n", " / "), flush=True)
    x = [b for b in S.POOL if .01 <= b[3] <= .05 and b[6] <= 3]; print("PROP prices all", json.dumps(S.summary(x)))
    for lo, hi in ((.01, .013), (.013, .017), (.017, .022), (.022, .03), (.03, .0501)):
        y = [b for b in x if lo <= b[3] < hi]
        if y: print("PROP prices", lo, hi, json.dumps(S.summary(y)), flush=True)


if __name__ == "__main__":
    for f in (prices, early):
        try: f()
        except Exception: print("PROP ERROR", traceback.format_exc()[-900:].replace("\n", " / "), flush=True)
