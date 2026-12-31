"""Can closing lines teach the college basketball rating something it keeps once the lines are gone? Notes: docs/cbb-line-teacher.md.

Every game is replayed with what was known that morning. Lines are the spreads inside sportsdataverse's ESPN play-by-play files (2017-23 and 2026-27;
2024-26 have none). Needs about 20 GB of downloads, read as a stream, and 15 minutes.   python -m research.cbb_line_teacher_study --data DIR [--write]
"""
from __future__ import annotations
import argparse, csv, io, json, urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
import cbb_line_teacher as T, college_rosters as R, past_lines as P
from models import college_hoops as H, college_rating as C

BASE = C.BASE; TRAIN, TEST, ALPHAS = tuple(range(2017, 2024)), 2027, np.logspace(1, 5, 13)
FILES = {"sch": "espn_mens_college_basketball_schedules/mbb_schedule_{}.csv", "tb": "espn_mens_college_basketball_team_boxscores/team_box_{}.csv", "pb": "espn_mens_college_basketball_player_boxscores/player_box_{}.csv"}


def download(d: Path, y: int) -> None:
    for k, f in FILES.items():
        if not (d / f"{k}_{y}.csv").exists(): urllib.request.urlretrieve(BASE + f.format(y), d / f"{k}_{y}.csv")
    if (y in TRAIN or y == TEST) and not (d / f"sp_{y}.csv").exists():
        with urllib.request.urlopen(BASE + f"espn_mens_college_basketball_pbp/play_by_play_{y}.csv") as u:
            seen = {}
            for r in csv.DictReader(io.TextIOWrapper(u, "utf-8", newline="")): seen.setdefault(r["game_id"], r.get("home_team_spread"))
        pd.DataFrame(seen.items(), columns=["gid", "home_spread"]).to_csv(d / f"sp_{y}.csv", index=False)


def season(d: Path, y: int):
    g = C.tidy("ncaab", pd.read_csv(d / f"sch_{y}.csv", low_memory=False)); real = H.http.get; H.http.get = lambda *a, **k: (d / f"tb_{y}.csv").read_bytes()
    try: box = H.read_team_box(y)
    finally: H.http.get = real
    b = R.read_box(y, source=d / f"pb_{y}.csv"); b["day"] = b["gid"].map(dict(zip(g["gid"], g["day"]))); return g, box, H.enrich(g, box), b.dropna(subset=["day"])


def walk(d: Path, y: int, prior: dict, last: dict) -> pd.DataFrame:
    g, box, full, b = season(d, y); lines = pd.read_csv(d / f"sp_{y}.csv", dtype={"gid": str}).dropna(subset=["home_spread"]).set_index("gid")["home_spread"]; rows = []; coef = R.state()["coef"]
    for i, day in enumerate(sorted(g["day"].unique())):
        q = g[(g["day"] == day) & g["gid"].isin(lines.index)]; seen = b[b["day"] < day]; here = set(q["h"]) | set(q["a"])
        if not len(q): continue
        begin = R.start(R.shares(seen, last), prior, coef) if len(seen) else None; few = seen[seen["t"].isin(here)]; rest = seen[~seen["t"].isin(here)]; out, worth, moves = {}, {}, {}
        if len(rest): few = pd.concat([few, pd.DataFrame([dict(gid="rest", p="rest", t="rest", min=rest["min"].sum(), name="", pts=0, ast=0, reb=0, v=rest["v"].sum(), day=rest["day"].max())])])      # keeps league averages right, and is much faster
        if len(few): worth = H.values(few, day, last); out = H.absent(H.sat_out(few, day), worth); moves = H.shifts(few, day, last)
        r = H.HoopsRating(full, day, prior, begin, out); r.values, r.moves = worth, moves; stats = H.season_stats(g, box, day) if i > 3 else {}; played = T.last_played(g, day)
        for x in q.itertuples():
            if x.h in r.games and x.a in r.games: rows.append({"gid": x.gid, "season": y, "day": day, "start": x.start, "h": x.h, "a": x.a, "neutral": x.neutral, "y": x.hs - x.as_, "line": float(lines[x.gid]), "x": T.features(r, x.h, x.a, x.neutral, day, stats, begin, prior, played)})
    return pd.DataFrame(rows)


def clean(d: pd.DataFrame) -> pd.DataFrame:
    """Some old lines have the favorite and underdog swapped. The rule reads our number and the line, never the score."""
    gap = (d["line"] - d["base"]).abs(); swapped = (gap > 6) & ((-d["line"] - d["base"]).abs() < gap) & (np.sign(d["line"]) != np.sign(d["base"])); print("swapped lines dropped", int(swapped.sum()))
    return d[~swapped & (d["line"].abs() <= 45)].sort_values(["start", "gid"]).reset_index(drop=True)


def fit(X: pd.DataFrame, y: np.ndarray) -> dict:
    """Ridge on standardized inputs. The penalty is the one with the lowest leave-one-out error."""
    mid = X.mean(); Z = X.fillna(mid); m, s = Z.mean(), Z.std(ddof=0); Z = ((Z - m) / s).values; mu = y.mean(); w, V = np.linalg.eigh(Z.T @ Z); best = None
    for a in ALPHAS:
        b = V @ ((V.T @ (Z.T @ (y - mu))) / (w + a)); lev = 1 / len(y) + ((Z @ V) ** 2 / (w + a)).sum(1); e = float(np.mean(((y - mu - Z @ b) / (1 - lev)) ** 2))
        if best is None or e < best[0]: best = (e, b)
    b = best[1] / s.values; return {"intercept": round(float(mu), 6), "weights": {k: [round(float(v), 7), round(float(c), 6)] for k, v, c in zip(X.columns, b, mid)}}


def past(q: pd.DataFrame, number: np.ndarray) -> np.ndarray:
    rows = [["ncaab", x.gid, x.day, x.h, x.a, float(v), None, None] for x, v in zip(q.itertuples(), q["line"].values - number)]; days = q["day"].values; before = {d: [r for r in rows if r[2] < d] for d in np.unique(days)}
    return np.array([(P.expect("ncaab", x.day, x.h, x.a, bool(x.neutral), rows=before[x.day]) or {}).get("margin", 0.) for x in q.itertuples()])


def interval(g: np.ndarray, day) -> list[float]:
    t = pd.DataFrame({"g": g, "d": day}).groupby("d")["g"].agg(["sum", "count"]).values; i = np.random.default_rng(0).integers(0, len(t), (3000, len(t))); b = t[i].sum(1); return [round(float(v), 3) for v in np.percentile(b[:, 0] / b[:, 1], [5, 95])]


def score(train: pd.DataFrame, q: pd.DataFrame) -> tuple[dict, np.ndarray]:
    m = fit(pd.DataFrame(list(train["x"])), ((train["line"] + train["y"]) / 2 - train["base"]).values); return m, np.array([T.adjust(x, m) for x in q["x"]])


def report(name: str, q: pd.DataFrame, adj: np.ndarray) -> None:
    b = q["base"].values; R_ = {"own number": b, "adjusted, no books": b + adj, "live: past lines": b + past(q, b), "test: adjusted + past lines": b + adj + past(q, b + adj), "closing line": q["line"].values}; y = q["y"].values
    for k, v in R_.items():
        g, h = (y - b) ** 2 - (y - v) ** 2, (y - R_["live: past lines"]) ** 2 - (y - v) ** 2; print(f"{name} {len(q)} | {k:28} miss {np.sqrt(np.mean((y - v) ** 2)):.3f} | saved against own {g.mean():+.2f} {interval(g, q['day'].values)} | against live {h.mean():+.2f} {interval(h, q['day'].values)}")


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--data", type=Path, required=True); ap.add_argument("--write", action="store_true"); a = ap.parse_args(); d = a.data; d.mkdir(parents=True, exist_ok=True)
    for y in range(2016, TEST + 1): download(d, y)
    prior, before = None, {}
    for y in range(2016, TEST):
        g, _, full, b = season(d, y); end = (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); prior = {**H.HoopsRating(full, end, prior).state(), "season": y}; before[y + 1] = (prior, R.players(b, prior["m"]))
    years = [*TRAIN, TEST]
    with ProcessPoolExecutor(2) as pool: z = pd.concat(pool.map(walk, [d] * len(years), years, *zip(*(before[y] for y in years))), ignore_index=True)
    z["base"] = [x["base"] for x in z["x"]]; z = clean(z)
    for y in TRAIN[2:]: q = z[z["season"] == y].reset_index(drop=True); report(str(y), q, score(z[z["season"] < y], q)[1])
    q = z[z["season"] == TEST].reset_index(drop=True); train = z[z["season"] < TEST]; m, adj = score(train, q); report("held-out 2026-27", q, adj)
    if a.write: T.MODEL.write_text(json.dumps({**m, "version": T.VERSION, "season": TEST, "trained_on": f"seasons 2017 to 2023, {len(train)} games", "replayed": {g: round(float(v), 3) for g, v in zip(q["gid"], adj)}}, separators=(",", ":")))


if __name__ == "__main__": main()
