"""Why our number and the books' line disagree, in plain words, most certain first.

Each reason has a level: "confirmed" (a reported fact), "likely" (our own numbers point to it) or "guess" (the best assumption when nothing else fits).
Reasons only explain. The one tested input that comes from the same evidence is props_shift(): NBA player props move the margin a little.

    python gap_reasons.py --dashboard dashboard.json [--dashboard ahead.json ...] --past past_lines.json --props props.json
"""
from __future__ import annotations
import argparse, json, os, re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import past_lines
from past_lines import finite

ET = ZoneInfo("America/New_York")
BIG = {"nba": (2., 3.5), "nfl": (2., 2.5), "ncaaf": (3., 3.5), "ncaab": (2.5, 3.5), "nhl": (None, .4), "soccer": (.35, .4)}      # margin, total: smaller gaps are ordinary
# How often our side of the closing spread covered when we were this far off (model/research/underdogs.py and college football, 2019-26)
RIGHT = {"nba": (3, .51, 1094), "nfl": (3, .495, 582), "ncaab": (3, .50, 2228), "ncaaf": (3.5, .50, 1609)}
GAP, GONE, CAP, NEED = .021, .024, 2.5, 5      # props_shift, fitted before 2026-03-16 (model/research/props_tell.py)
WORDS = {"attack": "offense", "defense": "defense", "results": "results", "talent": "roster", "season": "season so far", "recent": "recent form", "goalie": "goalie", "qb": "quarterback", "team": "overall strength", "shots": "shot quality", "finishing": "finishing", "form": "form", "pace": "pace", "saves": "goalkeeping", "powerplay": "power play", "penaltykill": "penalty kill"}


# ---------------------------------------------------------------- what player props say about a team
def tell(props: dict, results: dict, key: str, teams: tuple[str, str], now: datetime) -> dict | None:
    """Per team: how far his men's points lines sit from our projections, and the usual lines of men whose props are missing tonight."""
    rows = (props.get("games") or {}).get(key) or {}; out = {}
    for t in teams:
        men = {n: r["stats"]["pts"] for n, r in rows.items() if r.get("team") == t and "pts" in (r.get("stats") or {}) and finite(r["stats"]["pts"].get("line"))}
        if len(men) < NEED: return None
        seen, order = {}, sorted((g for k, g in (results.get("games") or {}).items() if k.startswith("nba:") and k != key and str(g.get("start")) < now.isoformat() and any(p.get("team") == t for p in g["players"].values())), key=lambda g: str(g.get("start")))
        for g in order:
            for n, p in g["players"].items():
                line = (p.get("close") or {}).get("pts", [None])[0]
                if p.get("team") == t and finite(line): c, v = seen.get(n, (0, line)); seen[n] = (c + 1, .8 * v + .2 * line)
        gone = sorted(((n, round(v, 1)) for n, (c, v) in seen.items() if c >= 3 and n not in men), key=lambda x: -x[1])
        gap = sum(m["line"] - m.get("own", m.get("proj")) for m in men.values() if finite(m.get("own", m.get("proj")))); out[t] = {"gap": round(gap, 1), "gone": gone, "n": len(men)}
    return out


def props_shift(x: dict | None, home: str, away: str) -> float:
    if not x: return 0.
    s = GAP * (x[home]["gap"] - x[away]["gap"]) - GONE * (sum(v for _, v in x[home]["gone"]) - sum(v for _, v in x[away]["gone"])); return round(max(-CAP, min(CAP, s)), 3)


def note(x: dict | None, shift: float, home: str, away: str) -> str:
    if not x or not shift: return ""
    t = away if shift > 0 else home; lost = [n for n, _ in x[t]["gone"]]
    return (f"No props posted tonight for {names(lost)} ({t}), who usually have them." if lost and sum(v for _, v in x[t]["gone"]) * GONE >= abs(shift) / 2 else f"Points props are higher against our projections for {home if shift > 0 else away} players than for {t} players.")


def from_files(key: str, home: str, away: str, now: datetime) -> tuple[float, dict | None]:
    """For the live model: the last published props and prop history. Nothing when they are missing or old."""
    try: p, r = (json.loads(Path(os.environ[k]).read_text()) for k in ("POSTED_PROPS", "PROP_HISTORY"))
    except (KeyError, OSError, ValueError): return 0., None
    at = stamp(p.get("generated_at"))
    if not at or not timedelta(0) <= now - at <= timedelta(hours=3): return 0., None
    x = tell(p, r, key, (home, away), now); return props_shift(x, home, away), x


# ---------------------------------------------------------------- reasons
def stamp(v):
    try: t = datetime.fromisoformat(str(v).replace("Z", "+00:00")); return t if t.tzinfo else None
    except ValueError: return None


# A headline counts only when it says something happened to a player, not for previews or "injury report" pages.
SAYS = re.compile(r"\b(?:out|doubtful|questionable|sidelined|miss(?:es|ing)?|won't play|will not play|will play|returns?|returning|cleared|suspended|opt(?:s|ed|ing)? out|opt[- ]outs?|upgraded|downgraded|ejected|season-ending|injures|injured)\b", re.I)
OLD = re.compile(r"injury report|snap .{0,20}skid|look to|worth exploring|depth chart|how to|preview|prediction|odds|picks?\b|tracker|spring practice|next season|\brecap\b|best games", re.I)
RUMOR = re.compile(r"guide|proposals?|rumou?rs?|linked to|could trade|mock", re.I)
PRO = re.compile(r"\b(?:Nuggets|Hornets|Pistons|Celtics|76ers|Sixers|Rockets|Pacers|Grizzlies|Bucks|Timberwolves|Pelicans|Knicks|Thunder|Magic|Suns|Trail Blazers|Spurs|Raptors|Jazz|Wizards|Mavericks|Warriors|Clippers|Lakers|Heat|Nets|Bulls|Cavaliers|Hawks|Kings|Broncos|Cardinals|Falcons|Ravens|Bills|Panthers|Bears|Bengals|Browns|Cowboys|Lions|Packers|Texans|Colts|Jaguars|Chiefs|Raiders|Chargers|Rams|Dolphins|Vikings|Patriots|Saints|Giants|Jets|Eagles|Steelers|49ers|Seahawks|Buccaneers|Titans|Commanders|Ducks|Bruins|Sabres|Flames|Hurricanes|Blackhawks|Avalanche|Blue Jackets|Stars|Red Wings|Oilers|Wild|Canadiens|Predators|Devils|Islanders|Rangers|Senators|Flyers|Penguins|Sharks|Kraken|Blues|Lightning|Maple Leafs|Canucks|Golden Knights|Capitals|Mammoth)\b")


def about(g: dict, title: str) -> bool:
    """A college game's headline must not be about a pro team that shares the city."""
    if not g["sport"].startswith("ncaa"): return True
    own = " ".join(str(g[s].get(k) or "") for s in ("home", "away") for k in ("name", "short")); return all(m in own for m in PRO.findall(title))


def names(xs, most=3):
    xs = list(dict.fromkeys(xs)); more = len(xs) - most; xs = xs[:most] + ([f"{more} more"] if more > 0 else [])
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""


def news(g: dict, teams: list[str], now: datetime) -> dict | None:
    """The freshest player-news headline from the last two days about one of these teams."""
    best = None
    for r in (g.get("news_review") or {}).get("reports") or []:
        t = stamp(r.get("published_at"))
        if t and timedelta(0) <= now - t <= timedelta(hours=48) and "availability" in (r.get("categories") or []) and SAYS.search(r["title"]) and not OLD.search(r["title"]) and about(g, r["title"]) and set(r.get("teams") or []) & set(teams) and (not best or t > best[0]): best = (t, r)
    return {"title": best[1]["title"], "url": best[1].get("url"), "publisher": best[1].get("publisher")} if best else None


def notable(g: dict, team: str) -> list[str]:
    """Men reported out who matter: they move our number, or they were regulars with player props."""
    ps = (((g.get("player_inputs") or {}).get("teams") or {}).get(team) or {}).get("players") or []; ps = [(abs(p["component_points"]), p["player"]) for p in ps if finite(p.get("component_points")) and abs(p["component_points"]) >= .25 and str(p.get("status")).lower() == "out"]
    ps += [((p.get("offense_loss") or 0) + (p.get("defense_loss") or 0), p["player"]) for p in (g.get("availability_adjustment") or {}).get("players") or [] if p.get("team") == team and p.get("p_out", 1.) == 1. and (p.get("offense_loss") or 0) + (p.get("defense_loss") or 0) >= .5]
    return [n for _, n in sorted(ps, reverse=True)]


def clue(g: dict, market: str) -> str:
    """What the line-move tracker already tied to this move, by timing."""
    x = (((g.get("news_review") or {}).get("investigation") or {}).get(market) or {}).get("timing_clues") or []; x = [t for t in x if t and not re.match(r"Trade \(", t) and not RUMOR.search(t)]; return next((t for t in x if "went from" in t), x[0] if x else "")


def moved(g: dict, market: str, start: str, teams: list[str], now: datetime, hurt: list[tuple[str, list[str]]]) -> tuple[str, dict]:
    """The sentence about a line move, with the best explanation we have for it."""
    c, h = clue(g, market), news(g, teams, now); men = [f"{names(ns, 2)} ({t})" for t, ns in hurt if ns]
    if c: return f"{start}. {c.rstrip('.')}.", {}
    if h: return f"{start}. The latest player news we found:", {"news": h}
    if men: return f"{start}. The likely reason is who's out: {' and '.join(men)}.", {}
    return f"{start}. We found no report that says why. Our best guess is a change in who's playing or heavy betting on that side.", {"level": "guess"}


def absent(g: dict, team: str) -> tuple[list[str], list[str]]:
    """Men listed out that we couldn't size, and men who may or may not play."""
    a = g.get("availability_adjustment") or {}; un = [p["player"] for p in a.get("players") or [] if p.get("team") == team and p.get("coverage") == "impact_not_quantified" and p.get("p_out", 1.) == 1.]
    maybe = [p["player"] for p in g.get("injury_report") or [] if isinstance(p, dict) and p.get("team") == team and str(p.get("status")).lower() in ("questionable", "day-to-day", "doubtful", "game time decision") and not p.get("report_stale")]; return un, maybe


def spread(g: dict, rows: list, now: datetime, x: dict | None) -> dict | None:
    sport = g["sport"]; big = BIG[sport][0]; line = next((m["consensus"].get("line") for m in g.get("markets") or [] if m.get("market") == "spread"), None); ours = (g.get("proj") or {}).get("margin_home")
    if big is None or not finite(line) or not finite(ours) or abs(-line - ours) < big: return None
    d = -line - ours; up, dn = (g["home"], g["away"]) if d > 0 else (g["away"], g["home"]); T, O = up["abbr"], dn["abbr"]; sg = 1 if d > 0 else -1; out = []; add = lambda level, kind, text, pts=None, **k: out.append({"level": level, "kind": kind, "text": text, **({"points": round(abs(pts), 1)} if pts is not None else {}), **k})
    # a star who may not play: where does the books' line sit between him playing and sitting?
    for s in g.get("scenarios") or []:
        a, b, p = ((s.get("plays") or {}).get("proj_margin_home"), (s.get("out") or {}).get("proj_margin_home"), s.get("p_out"))
        if not all(finite(v) for v in (a, b, p)) or abs(a - b) < 1.5: continue
        q = max(0., min(1., (-line - b) / (a - b))); mine = 1 - p
        # q: the chance of him playing that would put our number on the books' line
        if (q - mine) * (a - b) * sg > 0 and abs(q - mine) >= .15: add("likely", "questionable", f"{s['player']} ({s['team']}) is {str(s.get('status')).lower()}. We give him a {mine:.0%} chance to play. The books' line looks closer to " + ("him playing." if q > .85 else "him sitting." if q < .15 else f"{round(q * 20) * 5}%."), (q - mine) * (a - b))
    # props that are missing or low
    if x:
        lost = [n for n, v in x[O]["gone"] if v >= 9]; known = {p.get("player") for p in g.get("injury_report") or [] if isinstance(p, dict) and str(p.get("status")).lower() == "out"}; lost = [n for n in lost if n not in known]
        if lost: add("likely", "props", f"The books usually post props for {names(lost)} ({O}) but haven't tonight, which often means they aren't sure he'll play." if len(lost) == 1 else f"The books usually post props for {names(lost)} ({O}) but haven't tonight, which often means they aren't sure they'll play.")
        low = x[T]["gap"] - x[O]["gap"]
        if low >= 8: add("likely", "props", f"Points props lean the same way: {T} players' lines are higher against our projections than {O} players' lines are.")
    # the books have rated these teams differently for weeks
    day = stamp(g["start_utc"]).astimezone(ET).date().isoformat(); ids = g.get("team_ids") or {"home": g["home"]["abbr"], "away": g["away"]["abbr"]}
    if sport in past_lines.HALF and sport not in past_lines.WINNER:
        r = past_lines.rate(rows, sport, day, str(ids["home"]), str(ids["away"]), 5, -1); left = r - ((g.get("past_lines") or {}).get("margin") or 0.)
        if left * sg >= max(.7, .2 * abs(d)): add("likely", "standing", f"This isn't new. The books' lines have rated {T} about {abs(r):.0f} point{'s' if round(abs(r)) != 1 else ''} better than we have in recent games. We go most of the way with them, not all of it.", left)
    # the line moved their way since it opened
    mv = g.get("movement") or {}; a, b = mv.get("spread_open"), mv.get("spread_now")
    if finite(a) and finite(b) and (a - b) * sg >= 1.5:
        said, k = moved(g, "spread", f"The line has moved {abs(a - b):g} points towards {T} since it opened", [T, O], now, [(O, notable(g, O))]); add(k.pop("level", "likely"), "move", said, a - b, **k)
    # men out that we couldn't put a number on
    un, maybe = absent(g, O)
    if un: add("confirmed", "unsized", f"{names(un)} ({O}) {'is' if len(un) == 1 else 'are'} listed out, and we don't have enough on {'him' if len(un) == 1 else 'them'} to put a number on it. The books may.")
    if maybe and not any(r["kind"] == "questionable" for r in out): add("likely", "questionable", f"{names(maybe)} ({O}) may not play. The books may be counting on {'him' if len(maybe) == 1 else 'them'} sitting more than we are.")
    for q in (g.get("availability_adjustment") or {}).get("players") or []:
        if q.get("position") == "QB" and finite(q.get("offense_loss")) and q["offense_loss"] > 0: add("likely", "backup", f"{q['team']} will start a backup quarterback for {q['player']}. We take off {q['offense_loss'] + (q.get('defense_loss') or 0):.1f} points, but we can't judge the backup well. The books seem to rate him {'higher' if q['team'] == T else 'lower'} than we do.")
    return finish(g, "spread", d, f"The books have {T} {abs(d):.1f} {'goals' if sport == 'soccer' else 'points'} better than we do.", out, T, O, sg)


def total(g: dict, rows: list, now: datetime) -> dict | None:
    sport = g["sport"]; big = BIG[sport][1]; line = next(((m.get("consensus") or {}).get("line") for m in g.get("markets") or [] if m.get("market") == "total"), None); ours = (g.get("proj") or {}).get("total")
    if not finite(line) or not finite(ours): return None
    m = next(m for m in g["markets"] if m.get("market") == "total"); a, b = m["consensus"].get("fair_prob_a"), (m.get("model") or {}).get("prob_a"); low = sport in ("nhl", "soccer")
    # A goals line sits below the average number of goals, so there we compare chances of going over and turn them back into goals.
    if low and not (finite(a) and finite(b)): return None
    d = (a - b) / .22 if low else line - ours
    if abs(d) < big: return None
    sg = 1 if d > 0 else -1; way = "more" if d > 0 else "fewer"; unit = "goals" if low else "points"; out = []; add = lambda level, kind, text, pts=None, **k: out.append({"level": level, "kind": kind, "text": text, **({"points": round(abs(pts), 1)} if pts is not None else {}), **k})
    day = stamp(g["start_utc"]).astimezone(ET).date().isoformat(); ids = g.get("team_ids") or {"home": g["home"]["abbr"], "away": g["away"]["abbr"]}; two = f"{g['away']['abbr']} and {g['home']['abbr']}"
    if sport in past_lines.HALF:
        r = past_lines.rate(rows, sport, day, str(ids["home"]), str(ids["away"]), 6, 1); left = r - ((g.get("past_lines") or {}).get("total") or 0.)
        if left * sg >= .2 * abs(d): add("likely", "standing", f"This isn't new. In recent games the books have expected {'more' if d > 0 else 'less'} scoring from {two} than we have. We go most of the way with them, not all of it.", left)
    mv = g.get("movement") or {}; a, b = mv.get("total_open"), mv.get("total_now")
    if finite(a) and finite(b) and (b - a) * sg >= (1.5 if unit == "points" else .25):
        two_ = [g["home"]["abbr"], g["away"]["abbr"]]; said, k = moved(g, "total", f"The total has moved {'up' if b > a else 'down'} {abs(b - a):g} since it opened", two_, now, [(t, notable(g, t)) for t in two_] if b < a else []); add(k.pop("level", "likely"), "move", said, b - a, **k)
    w = next((v for k, v in ((g.get("how") or {}).get("total") or {}).get("pieces") or [] if k == "weather"), 0.)
    if w * sg < -.4: add("likely", "weather", f"We take off {abs(w):.1f} for the weather. The books may expect it to matter less.", w)
    if sg < 0:
        men = [m for t in ("home", "away") for m in sum(absent(g, g[t]["abbr"]), [])]
        if men: add("likely", "questionable", f"{names(men)} may not play, and the books may be counting on less scoring because of it.")
    return finish(g, "total", d, f"The books expect {abs(d):.1f} {way} {unit} than we do.", out, None, None, sg)


def finish(g: dict, market: str, d: float, head: str, out: list, T, O, sg: int) -> dict:
    h = g.get("how") or {}; part = h if market == "spread" else h.get("total") or {}
    # Nothing explains at least a third of it: say which part of our own number is the most likely culprit.
    if sum(r.get("points") or 0 for r in out) < abs(d) / 3 and not any(r["level"] == "confirmed" for r in out):
        ps = [(k, v) for k, v in part.get("pieces") or [] if v * sg < 0 and k.rsplit("_", 1)[0] in WORDS and k.endswith(("_home", "_away"))]
        if ps:
            k, v = max(ps, key=lambda p: abs(p[1])); kind, side = k.rsplit("_", 1); t = g[side]["abbr"]; good = (v > 0) == (side == "home") if market == "spread" else (v > 0) == (kind not in ("defense", "goalie", "saves", "penaltykill"))
            out.append({"level": "guess", "kind": "ours", "text": f"Our best guess: we may be too {'high' if good else 'low'} on {t}'s {WORDS[kind]}. It's the biggest part of our number pulling away from the books, and we found no news that explains the gap."})
        else: out.append({"level": "guess", "kind": "unknown", "text": "We found no news that explains this. When that happens, assume the books know something we don't."})
    order = {"confirmed": 0, "likely": 1, "guess": 2}; out.sort(key=lambda r: (order[r["level"]], -(r.get("points") or 0)))
    x = {"market": market, "gap": round(abs(d), 1), "head": head, "reasons": out[:4]}; t = RIGHT.get(g["sport"])
    if market == "spread" and t and abs(d) >= t[0]: x["trust"] = f"In past games where we were {t[0]:g}+ points from the closing spread, our side covered {round(t[1] * 100)}% of the time ({t[2]:,} games). Treat this as a reason to look closer, not as an edge."
    return x


def explain(dash: dict, ledger: list, props: dict, results: dict, now: datetime) -> int:
    n = 0
    for g in (dash.get("slate") or []) + (dash.get("cards") or []) + (dash.get("games") if isinstance(dash.get("games"), list) else []):
        g.pop("gap_reasons", None); start = stamp(g.get("start_utc"))
        if g.get("sport") not in BIG or not start or start <= now or g.get("result"): continue
        try:
            x = tell(props, results, f"nba:{g['event_id']}", (g["home"]["abbr"], g["away"]["abbr"]), now) if g["sport"] == "nba" else None
            found = [r for r in (spread(g, ledger, now, x), total(g, ledger, now)) if r]
            if found: g["gap_reasons"] = found; n += 1
        except Exception as e: print(f"WARNING: no gap reasons for {g.get('sport')}:{g.get('event_id')}: {e!r}")
    return n


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--dashboard", type=Path, action="append", required=True); ap.add_argument("--past", type=Path); ap.add_argument("--props", type=Path); ap.add_argument("--results", type=Path); a = ap.parse_args(argv)
    read = lambda p: json.loads(p.read_text()) if p and p.exists() else {}; rows = past_lines.load(a.past); props, results = read(a.props), read(a.results); now = datetime.now(timezone.utc)
    for f in a.dashboard:
        if not f.exists(): continue
        d = json.loads(f.read_text()); n = explain(d, rows, props, results, now); f.write_text(json.dumps(d, ensure_ascii=False)); print(f"Gap reasons {f.name}: {n} games")


if __name__ == "__main__": main()
