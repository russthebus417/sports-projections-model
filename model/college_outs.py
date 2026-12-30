"""Who is missing from a bowl or playoff game, and what that has been worth. Runs inside the normal update, with no outside help.

Names come from three public bowl trackers, read every three hours (hourly close to kickoff) and only while each site's robots.txt allows it.
Two different sites must agree before a player is listed. The adjustment comes from our own box scores (research/college_absences.py):
on football 2019-24, a missing regular quarterback was worth about 4 points, and missing runners and receivers up to 8 times their share
of the team's yards. Both also improved forecasts in 2025 and 2026, which weren't used to set them.
"""
from __future__ import annotations

import html
import io
import re
import time
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from urllib import robotparser
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pandas as pd

import config
from data import http

AGENT = {"User-Agent": "Mozilla/5.0 (compatible; sports-projections-model; +https://github.com/russthebus417/sports-projections-model)", "Accept": "text/html"}
SITES = {"Sports Betting Dime": lambda y: f"https://www.sportsbettingdime.com/news/college-football/{y}-bowl-opt-out-tracker-players-injuries/",
         "Sportsbook Review": lambda y: f"https://www.sportsbookreview.com/picks/college-football/opt-out-tracker-injuries-transfers-coaching-changes-bowl-games-{y}-{(y + 1) % 100:02d}/",
         "Covers": lambda y: "https://www.covers.com/ncaaf/bowl-game-opt-out-tracker"}
EVERY, KEEP = 3 * 3600, 36 * 3600         # seconds between reads, and how long the last good copy of a page may stand in
# QB_MARGIN: what a missing regular quarterback costs when his backup has hardly thrown a college pass. college_player_context.apply_replacement() takes some of it back
# for a backup who has (research/cfb_qb_out.py: 1,330 games without the regular quarterback, 2015 to 2026).
# SKILL_MARGIN: per whole share of a team's yards missing. research/cfb_absence_size.py, 2,364 games from 2022 to 2026: 8 was right in bowls, where whole groups sit out, and far too
# much before them. At 3 we were closer to the closing line in all five seasons.
SKILL_BOWL = 8.0
QB_MARGIN, SKILL_MARGIN, QB_TOTAL, SKILL_TOTAL, USUAL = 2.86, 3.0, -2.1, -7.8, 0.107      # USUAL: share of yards missing in an ordinary game
# Bowls and playoffs cost a team far more when its regular quarterback is gone. research/cfb_bowl_qb.py: 77 such games since 2016. Closing lines put it at about 7 points
# and final margins higher still. Every size from 4 to 7 beat the old one in each season from 2022 to 2026, on both; 6 is in the middle.
QB_BOWL = 6.0
# Regular defenders, by their share of recent tackles. research/college_defense_out.py: on totals the sign held (+3.6 in 2019-23, +12.3 in 2024-26) and unseen
# games improved a little; on margins it did not settle on a sign (+6.4, then -1.4). Both get small weights on purpose: about 0.2 points for a man with a tenth of the tackles.
DEF_MARGIN, DEF_TOTAL, DEF_USUAL, DEFENDERS = 2.0, 4.5, 0.075, 12
# Players no box score covers, by how often they started their team's last five games. research/college_starts.py: 621 games since starters were first recorded
# (Oct 2025), so these are about half of what that small sample showed. Points of margin, then of total, for a man who had started every game.
STARTS = {"offensive_line": (.4, -.8), "defensive_line": (.3, .3), "linebackers": (.3, .3), "secondary": (.3, .3), "skill": (.3, 0.0)}
START_USUAL = .5      # linemen an ordinary team is missing, for the total
VERSION = "college_absences_v4"
FADE, QB_SHARE = 0.85, 0.40               # older games count less; the regular quarterback has at least this share of recent passes
SEASON = 0.97                             # yards and tackles fade as slowly as our ratings do: a man hurt three games ago is still in most of what we rate
WEIGHT = {"Out": 1.0, "Doubtful": .75, "In portal": .75, "Questionable": 0.3}       # a judgement: most portal players sit, some don't. NFL players listed questionable sat 31% of the time.
COACH = re.compile(r"^(HC|OC|DC|AC|STC|GM|QBC|Co-?.*|.*coach.*)$", re.I)
squash = lambda s: re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def person(name: str) -> tuple[str, str]:
    """(last name, first letter), so "Rico Flores" and "Rico Flores Jr." are one player."""
    w = [x for x in re.sub(r"[^\w\s'’.-]", "", name).replace(".", " ").split() if x.lower() not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return (squash(w[-1]), squash(w[0])[:1]) if len(w) > 1 else (squash(name), "")


# ---------- Reading the pages ----------
def tidy(page: str) -> str:
    page = re.sub(r"<(script|style|svg|head)\b.*?</\1>", " ", page, flags=re.S | re.I)
    return re.sub(r"\s+", " ", page)


text = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).replace(" ,", ",").strip()


def team_finder(teams: list[dict]):
    """Heading -> our team abbreviation. A school's short name first, then the only team whose full name starts that way."""
    short = {squash(t["short"]): t["abbr"] for t in teams}; full = {squash(t["name"]): t["abbr"] for t in teams}
    def find(label: str):
        k = squash(label)
        if not k: return None
        if k in short or k in full: return short.get(k) or full.get(k)
        hit = {a for n, a in full.items() if n.startswith(k)}
        return hit.pop() if len(hit) == 1 else None
    return find


def judge(status: str, note: str = "") -> str | None:
    """out, portal, absent (hasn't been playing), maybe, in, or None when it says nothing about the game."""
    s, n = status.lower().replace("’", "'"), note.lower().replace("’", "'"); both = s + " " + n
    if re.search(r"hired|fired|parted ways|promoted|first half", s): return None
    if re.search(r"\b(cleared|plans? to play|will play|expected to play|intends to play)\b", both): return "in"
    if re.search(r"questionable|doubtful|\btbd\b|watch|emergency", s): return "maybe"
    if re.search(r"\bopt(ed|s|ing)?[ -]?outs?\b|\bout\b|ineligible|suspended|season-ending|won't play|not playing", s) or re.match(r"out\b", n): return "out"
    if re.search(r"portal|transfer", s): return "portal"
    if "hasn't played" in n: return "absent"
    return "maybe" if re.search(r"injur|declared", s) else None


def why(status: str, note: str = "") -> str | None:
    s = (status + " " + note).lower()
    for pat, say in ((r"portal|transfer", "Transfer portal"), (r"draft|\bopt(ed)?[ -]?outs?\b", "Opted out"), (r"suspend", "Suspended"), (r"ineligible", "Ineligible"),
                     (r"injur|surgery|acl|knee|ankle|hand|shoulder|leg|foot|season-ending|hasn't played", "Injured")):
        if re.search(pat, s): return say
    return None


def parse(site: str, page: str, find) -> list[dict]:
    page, out, team = tidy(page), [], None
    def add(team, name, pos, status, note=""):
        pos = pos.strip().upper(); kind = judge(status, note)
        if team and kind and name and re.fullmatch(r"[A-Z/]{1,8}", pos) and not COACH.match(pos): out.append({"team": team, "name": name.strip(), "pos": pos, "kind": kind, "why": why(status, note)})
    for tag, body in re.findall(r"<(h[2-5]|li|tr)\b[^>]*>(.*?)</\1>", page, re.S | re.I):
        tag = tag.lower()
        if tag[0] == "h":
            label = text(body)
            if site == "Covers": label = re.sub(r"\s*opt-outs, injuries.*$", "", label)
            if site != "Sportsbook Review": team = find(label)
        elif tag == "li" and site == "Sports Betting Dime":
            m = re.match(r"\s*<strong>(.*?)</strong>\s*\((.*?)\)", body, re.S)
            if m and "," in text(m[1]):
                name, pos = text(m[1]).rsplit(",", 1); add(team, name, pos, text(m[2]))
        elif tag == "tr":
            c = [text(x) for x in re.findall(r"<td\b[^>]*>(.*?)</td>", body, re.S | re.I)]
            if len(c) != 4: continue
            if site == "Sportsbook Review": add(find(c[0]), c[1], c[2], c[3])
            elif site == "Covers" and "," in c[0]:
                name, pos = c[0].rsplit(",", 1); add(team, name, pos, c[1], c[3])
    return out


def allowed(url: str) -> bool:
    p = urlparse(url); raw = http.get(f"{p.scheme}://{p.netloc}/robots.txt", as_json=False, cache_seconds=24 * 3600, headers=AGENT)
    r = robotparser.RobotFileParser(); r.parse(raw.decode("utf-8", "replace").splitlines())
    return r.can_fetch("sports-projections-model", url)


def refresh(saved: dict, season: int, teams: list[dict], now: float | None = None, fetch=None, every: float = EVERY) -> dict:
    """saved: {site: {"at": seconds, "rows": [...]}}. A page that fails or suddenly reads as empty keeps its last good copy for a while."""
    now = now or time.time(); find = team_finder(teams); out = {}
    fetch = fetch or (lambda url: http.get(url, as_json=False, headers=AGENT).decode("utf-8", "replace") if allowed(url) else "")
    for site, url in SITES.items():
        old = saved.get(site) or {}
        if now - max(old.get("at", 0), old.get("attempted_at", 0)) < every and now - old.get("at",0) < KEEP: out[site] = old; continue
        try:
            rows = parse(site, fetch(url(season)), find)
        except Exception as e:
            print(f"WARNING: {site} not read: {e!r}"); rows = []
        if len(rows) >= 5: out[site] = {"at": now, "rows": rows}
        elif now - old.get("at", 0) < KEEP: out[site] = {**old, "attempted_at": now}
    return out


def agree(pages: dict, season: int | None = None) -> dict[str, list[dict]]:
    """Team -> players at least two sites name. One site alone is never enough."""
    by = defaultdict(dict)
    for site, p in pages.items():
        for r in p["rows"]:
            k = (r["team"], *person(r["name"])); by[k].setdefault(site, r)
    out = defaultdict(list)
    for (team, *_), seen in by.items():
        kinds = [r["kind"] for r in seen.values()]; n = kinds.count
        if len(seen) < 2: continue
        if n("in"): status = "Questionable" if n("out") else None
        elif n("out") >= 2 or (n("out") and n("portal") + n("absent")): status = "Out"
        elif n("out"): status = "Doubtful"
        elif n("portal"): status = "In portal"
        else: status = "Questionable"
        if not status: continue
        r = max(seen.values(), key=lambda r: len(r["name"])); reasons = [x["why"] for x in seen.values() if x["why"]]
        if reasons.count("Suspended") < 2: reasons = [x for x in reasons if x != "Suspended"]      # never on one site's word
        out[team].append({"team": team, "player": r["name"], "position": r["pos"], "status": status, "detail": (max(reasons, key=reasons.count) if reasons else "Reason not given") + (", not confirmed for this game" if status == "In portal" else ""),
                          "date": datetime.fromtimestamp(max(seen[s].get("at", pages[s].get("at", 0)) for s in seen), timezone.utc).isoformat(timespec="seconds"), "source": ", ".join(sorted(seen)),
                          "source_checks": [{"name": s, "checked_at": datetime.fromtimestamp(seen[s].get("at",pages[s].get("at",0)), timezone.utc).isoformat(timespec="seconds"),
                                             "reported": seen[s]["kind"], "url": seen[s].get("url") or (SITES[s](season) if season and s in SITES else None)}
                                            for s in sorted(seen)]})
    rank = {"Out": 0, "Doubtful": 1, "In portal": 2, "Questionable": 3}
    return {t: sorted(v, key=lambda x: (x["position"] != "QB", rank[x["status"]], x["player"])) for t, v in out.items()}


def _words(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _stamp(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError, TypeError):
        return None


def coach_news(pages, games, articles, now):
    """Second-source evidence, not headline-based inference.

    Require a named athlete already in a bowl tracker's structured list, ESPN
    team and athlete tags, an explicit game-specific availability statement in
    the article description, and attribution to a coach. No odds or estimates
    are derived here. Only exact pregame events can receive these rows.
    """
    candidates = defaultdict(dict)
    for page in pages.values():
        for row in page.get("rows") or []:
            if not isinstance(row,dict) or row.get("kind") not in ("out","portal","maybe","absent","in"):
                continue
            candidates[row.get("team")].setdefault(_words(row.get("name")),row)
    out = {}
    for g in games:
        note = _words(g.get("note"))
        if not note or not g.get("start") or g["start"] <= now:
            continue
        # Sponsor prefixes can differ by outlet. The named bowl is still required.
        tokens=note.split()
        bowl=" ".join(tokens[-2:])
        if len(bowl)<7 or "bowl" not in bowl: continue
        found={}
        for article in articles or []:
            pub=_stamp(article.get("published"))
            modified=_stamp(article.get("lastModified"))
            if not pub or not now-timedelta(days=7)<=pub<=now or (modified and modified>now):
                continue
            description=_words(article.get("description"))
            if bowl not in description or not re.search(r"\bcoach(?: [a-z]+){1,5} (?:told|said|confirmed|announced)\b",description):
                continue
            if re.search(r"\b(?:could|might|may|expected|uncertain|questionable|if|denied|false|incorrect|rumou?r|unconfirmed|unclear|whether|not clear|not sure|speculat\w*)\b",description):
                continue
            # Link must come from the actual ESPN article.
            url=(((article.get("links") or {}).get("web") or {}).get("href"))
            try: parsed=urlparse(url or "")
            except ValueError: continue
            if parsed.scheme!="https" or parsed.hostname not in ("www.espn.com","espn.com"): continue
            tags=article.get("categories") or []
            team_ids={str(tag.get("teamId") or (tag.get("team") or {}).get("id")) for tag in tags if tag.get("type")=="team" and str(tag.get("sportId"))=="23"}
            athlete_names={_words((tag.get("athlete") or {}).get("description") or tag.get("description")) for tag in tags if tag.get("type")=="athlete" and str(tag.get("sportId"))=="23"}
            for side in ("home","away"):
                t=g[side]; team=t["abbr"]
                if str(t["id"]) not in team_ids: continue
                for name,row in candidates[team].items():
                    if not name or name not in athlete_names: continue
                    if name in candidates[g["away" if side=="home" else "home"]["abbr"]]: continue
                    # Strict adjacent named-player predicate, with the game in the same sentence clause.
                    event = r"(?:the )?(?:"+re.escape(note)+"|"+re.escape(bowl)+")"
                    prefix=r"\b"+re.escape(name)+r" (?:has been |was |is )?"
                    excluded = re.search(prefix+r"(?:will miss|will not play in|won t play in|ruled out for|ruled out of|out for) "+event+r"\b",description)
                    included = re.search(prefix+r"(?:will play in|will start in|cleared to play in) "+event+r"\b",description)
                    # Do not accept a vague article with both conflicting assertions.
                    if bool(excluded)==bool(included): continue
                    k=(team,name); old=found.get(k)
                    stamp=max(pub,modified or pub).timestamp()
                    if not old or stamp>old["at"]:
                        # A named replacement is a second fact, not an inference from
                        # depth-chart order. Require explicit starter wording in this
                        # same coach-attributed, game-specific, team-tagged report.
                        starters=[]
                        if excluded and row.get("pos")=="QB" and team_ids=={str(t["id"])}:
                            raw_desc=str(article.get("description") or "")
                            # Names can be missing from athlete tags for newly
                            # promoted backups. Permit explicit named QB statements
                            # in the same single-team report, but never use them
                            # without a unique prior box-score match on that team.
                            named=set(athlete_names)-{name,""}
                            for hit in re.finditer(r"\b([A-Z][a-zA-Z'’.-]+ [A-Z][a-zA-Z'’.-]+) (?:will make (?:his|the) first (?:career )?start|will start at quarterback|will start under center)",raw_desc):
                                named.add(_words(hit[1]))
                            for candidate in named-{name,""}:
                                if re.search(r"\b"+re.escape(candidate)+r" (?:will start (?:at quarterback|under center|in (?:the )?"+re.escape(bowl)+r"|against)|will make (?:his|the) first (?:career )?start|is (?:the|our) starting quarterback)\b",description) or re.search(r"\b"+r"\W+".join(map(re.escape,candidate.split()))+r" will start[.!?,;]|\b"+re.escape(candidate)+r" will start$",raw_desc,re.I):
                                    starters.append(candidate)
                        replacement=({"name":starters[0],"source":"ESPN coach report","url":url,
                                      "published_at":pub.isoformat(),"event_id":str(g["id"]),"team_id":str(t["id"])}
                                     if len(starters)==1 else None)
                        found[k]={**row,"kind":"out" if excluded else "in","at":stamp,"url":url,
                                  "why":"Injured" if excluded and re.search(r"\b(?:injur|surgery|fractur)",description) else row.get("why"),
                                  "replacement":replacement,"published_at":pub.isoformat()}
        if found: out[str(g["id"])]=list(found.values())
    return out


def merge_coach_news(saved, latest, games, now):
    """Retain a specific verified pregame report if a rotating news feed drops it."""
    out={}
    for g in games:
        k=str(g["id"]); start=g.get("start")
        if not start or start<=now: continue
        identity=[start.isoformat(),g["home"]["abbr"],g["away"]["abbr"]]
        old=saved.get(k) or {}
        prior=(old.get("rows") or []) if old.get("identity")==identity else []
        rows={}
        for row in prior+(latest.get(k) or []):
            at=row.get("at",0)
            if not now.timestamp()-7*86400<=at<=now.timestamp(): continue
            key=(row["team"],_words(row["name"]))
            if key not in rows or at>=rows[key]["at"]: rows[key]=row
        if rows: out[k]={"identity":identity,"rows":list(rows.values())}
    return out


def game_reports(pages, confirmed, games, season):
    """Use the existing two-source agreement and sizing rules, scoped to this bowl."""
    out={}
    for g in games:
        if not g.get("note"): continue
        k=str(g["id"]); rows=(confirmed.get(k) or {}).get("rows") or []
        sources=dict(pages)
        if rows:
            sources["ESPN coach report"]={"at":max(r["at"] for r in rows),"rows":rows}
        if len(sources)<2: continue
        named=agree(sources,season)
        out[k]=named.get(g["away"]["abbr"],[])+named.get(g["home"]["abbr"],[])
        for player in out[k]:
            matches=[r for r in rows if r.get("team")==player["team"] and _words(r["name"])==_words(player["player"])]
            if len(matches)==1 and player["status"]=="Out" and matches[0].get("replacement"):
                player["replacement"]=matches[0]["replacement"]
    return out


# ---------- What they were worth ----------
BOX = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_player_box/player_box_{season}.csv"


def usage(d: pd.DataFrame, order: dict[str, str]) -> dict:
    """Box rows and {game id: day} -> {ESPN team id: [(name, share of recent passes, share of recent rushing and receiving yards, share of recent tackles)]}."""
    n = lambda c: pd.to_numeric(d[c], errors="coerce").fillna(0)
    x = pd.DataFrame({"gid": pd.to_numeric(d["game_id"], errors="coerce"), "t": pd.to_numeric(d["team_id"], errors="coerce"), "p": pd.to_numeric(d["athlete_id"], errors="coerce"), "name": d["athlete_name"],
                      "att": pd.to_numeric(d["completions/passingAttempts"].astype(str).str.split("/").str[1], errors="coerce").fillna(0), "yds": n("rushingYards").clip(lower=0) + n("receivingYards").clip(lower=0), "tk": n("totalTackles") if "totalTackles" in d else 0.0}).dropna(subset=["gid", "t", "p"])
    x[["gid", "t", "p"]] = x[["gid", "t", "p"]].astype(int).astype(str); x["day"] = x["gid"].map(order); x = x.dropna(subset=["day"])
    x = x.groupby(["t", "day", "p"], as_index=False).agg(name=("name", "last"), att=("att", "sum"), yds=("yds", "sum"), tk=("tk", "sum")); x.loc[x["att"] >= 5, "yds"] = 0      # a quarterback's own runs belong to the quarterback
    out = {}
    for t, g in x.groupby("t"):
        days = sorted(g["day"].unique())
        if len(days) < 4: continue
        ago = {k: len(days) - 1 - i for i, k in enumerate(days)}; w, slow = (g["day"].map({k: f ** n for k, n in ago.items()}) for f in (FADE, SEASON)); s = g.assign(att=g["att"] * w, yds=g["yds"] * slow, tk=g["tk"] * slow).groupby("p").agg(name=("name", "last"), att=("att", "sum"), yds=("yds", "sum"), tk=("tk", "sum"))
        out[t] = [(r.name_, r.a, r.y, r.k) for r in pd.DataFrame({"name_": s["name"], "a": s["att"] / max(s["att"].sum(), 1), "y": s["yds"] / max(s["yds"].sum(), 1), "k": s["tk"] / max(s["tk"].sum(), 1)}).itertuples() if r.a > .02 or r.y > .01 or r.k > .01]
    return out


def read_box(season: int) -> pd.DataFrame:
    from college_player_context import BOX_COLUMNS
    want = BOX_COLUMNS
    return pd.read_csv(io.BytesIO(http.get(BOX.format(season=season), as_json=False, cache_seconds=6 * 3600)), usecols=lambda c: c in want, low_memory=False)


def bowl(game: dict) -> bool:
    d = game.get("start"); d = d.astimezone(ZoneInfo(config.LOCAL_TZ)) if d else None
    return bool(d and (d.month == 1 or (d.month == 12 and d.day >= 14)))


def qb_margin(game: dict) -> float:
    """What a missing regular quarterback costs, before his own quality and his backup's are counted."""
    return QB_BOWL if bowl(game) else QB_MARGIN


def names(name: str) -> set[tuple[str, str]]:
    """person() for a name and, when a nickname is quoted in it, for both ways of writing it."""
    m = re.match(r'(.+?)\s+["“”‘(](.+?)["“”’)]\s+(.+)', str(name)); return {person(name), person(f"{m[1]} {m[3]}"), person(f"{m[2]} {m[3]}")} if m else {person(name)}


def seen(d: pd.DataFrame, order: dict[str, str]) -> dict:
    """{team: {"days": its game days, "last": {player: the last day he recorded any stat}}}, from the same box scores as usage()."""
    x = pd.DataFrame({"day": pd.to_numeric(d["game_id"], errors="coerce").fillna(0).astype(int).astype(str).map(order), "t": pd.to_numeric(d["team_id"], errors="coerce").fillna(0).astype(int).astype(str), "name": d["athlete_name"].astype(str)}).dropna(subset=["day"])
    return {t: {"days": sorted(g["day"].unique()), "last": g.groupby("name")["day"].max().to_dict()} for t, g in x.groupby("t")}


QUIET = 3        # team games in a row without a stat before we say a runner, receiver or defender hasn't been playing


def settle_rest(game: dict, audit: dict, record: dict | None) -> dict:
    """Last step, for men still without a number. If he hasn't been playing, our rating already comes from games without him; if he has a small role, there is
    nothing to take off. Linemen and kickers rarely show in box scores, so they stay listed as unknown unless starting lineups answered it."""
    from college_units import groups
    for side in ("home", "away"):
        t = (record or {}).get(str(game[side]["id"]))
        if not t or len(t["days"]) < 4: continue
        for row in audit["players"]:
            if row["team"] != game[side]["abbr"] or row.get("coverage") != "impact_not_quantified" or not row.get("p_out"): continue
            if not groups(row.get("position")) & {"defensive_line", "linebackers", "secondary", "skill", "quarterback"}: continue
            who = names(row["player"]); mine = [d for n, d in t["last"].items() if person(n) in who]; recent = t["days"][-QUIET]
            if len(mine) > 1: continue
            if not mine and any(person(n)[0] in {w[0] for w in who} and d >= recent for n, d in t["last"].items()): continue      # maybe the same man under another first name
            if mine and mine[0] >= recent: row.update(coverage="small_role", reason="a small part of the team's recent games, so there's nothing to take off")
            else: row.update(coverage="not_a_regular", reason=(f"hasn't recorded a stat since {datetime.fromisoformat(mine[0]):%b} {int(mine[0][-2:])}" if mine else "no stats this season") + ", so our rating already comes from games without him")
    return recount(audit)


def recount(audit: dict) -> dict:
    """Keep the "no quantified impact" note in step with who is really left."""
    left = [r for r in audit["players"] if r.get("coverage") == "impact_not_quantified" and r.get("p_out")]
    audit["limitations"] = [f"{len(left)} listed players have no quantified impact (including roles not covered by QB/rushing/receiving usage). Zero extra adjustment is not evidence of zero impact; prior absences may already be in team ratings." if "have no quantified impact" in x else x for x in audit["limitations"] if left or "have no quantified impact" not in x]
    return audit


def cost(players: list[dict], use: list[tuple] | None) -> tuple[float, float, dict[str, tuple[float, float]]]:
    """(regular quarterback missing, share of yards missing) for one team, each player's part, and marks the quarterback on his row."""
    qb = skill = 0.0; part: dict[str, tuple[float, float]] = {}
    if not use: return qb, skill, part
    lead = max(use, key=lambda u: u[1]); top = {u[0] for u in sorted(use, key=lambda u: -u[2])[:6]}
    for x in players:
        w = weight(x["status"]); k = names(x["player"]); hit = [u for u in use if person(u[0]) in k]; x.pop("starting_qb", None)
        if len(hit) != 1 or x["player"] in part: continue
        if hit[0] is lead and lead[1] > QB_SHARE: x["starting_qb"] = True; qb = w * lead[1]; part[x["player"]] = (qb, 0.0)
        elif hit[0][0] in top: skill += w * hit[0][2]; part[x["player"]] = (0.0, w * hit[0][2])
    return qb, skill, part


def defense(players: list[dict], use: list[tuple] | None) -> dict[str, float]:
    """Share of the team's tackles this season each missing regular defender made."""
    if not use or len(use[0]) < 4: return {}
    top = {u[0] for u in sorted(use, key=lambda u: -u[3])[:DEFENDERS] if u[3] >= .02}; out: dict[str, float] = {}
    for x in players:
        k = names(x["player"]); hit = [u for u in use if person(u[0]) in k]; w = weight(x["status"])
        if w and len(hit) == 1 and hit[0][0] in top and x["player"] not in out: out[x["player"]] = w * hit[0][3]
    return out


weight = lambda status: {k.lower(): v for k, v in WEIGHT.items()}.get(str(status).lower(), 0.0)


def apply_starts(game: dict, margin: float, total: float, audit: dict, exposure: dict | None) -> tuple[float, float, dict]:
    """Second step, for listed-out players without a box-score value: linemen and others are sized by recent starts, and backups are marked as such."""
    known = {(r["team"], person(r["player"])): r for r in (exposure or {}).get("players") or [] if r.get("coverage") == "prior_starts"}; lost = {"home": [0., 0.], "away": [0., 0.]}
    for side in ("home", "away"):
        used = 0.
        for row in audit["players"]:
            r = known.get((row["team"], person(row["player"])))
            if row["team"] != game[side]["abbr"] or row.get("coverage") != "impact_not_quantified" or not r or not row.get("p_out"): continue
            may = float(row["p_out"]); share, (m, t) = r["start_share"], STARTS.get(r["unit"], (0., 0.))
            if share < .5 or not m:
                row.update(coverage="not_a_regular", reason="started fewer than half of his team's last five games, so our rating already plays without him" if m else "he hasn't been a regular lately, so our rating already plays without him" if str(row.get("position")) == "QB" else "this role isn't worth sizing"); continue
            if r["unit"] == "offensive_line": over = max(0., used + share * may - START_USUAL) - max(0., used - START_USUAL); used += share * may
            else: over = share * may
            m, t = m * share * may, t * over; off, back = (m - t) / 2, (m + t) / 2; lost[side][0] += off; lost[side][1] += back
            row.update(status="estimated", coverage="starts_estimate", offense_loss=round(off, 2), defense_loss=round(back, 2), reason=f"started {r['starts']} of his team's last {r['covered_games']} games, counted lightly because starters have only been recorded since late 2025" + ("" if may >= 1 else f", and at {may:.0%} because he may play"))
    recount(audit)
    if any(sum(map(abs, v)) for v in lost.values()):
        h, a = (total + margin) / 2 - lost["home"][0] + lost["away"][1], (total - margin) / 2 - lost["away"][0] + lost["home"][1]; margin, total = h - a, h + a
        audit["adjusted"] = {"home_score": round(h, 2), "away_score": round(a, 2)}; audit["margin_delta"] = round(margin - audit["baseline"]["margin_home"], 2); audit["total_delta"] = round(total - audit["baseline"]["total"], 2)
    return margin, total, audit


def apply(game: dict, margin: float, total: float, report: list[dict] | None, use: dict) -> tuple[float, float, dict]:
    """Adjusted margin and total, with the same before-and-after record as models/college_availability.py so both are shown and graded alike.

    Each player's effect is split into points his team loses and points the opponent gains; the parts add up to the tested margin and total effects."""
    h0, a0 = (total + margin) / 2, (total - margin) / 2; loss = {}; rows = []; limits = []
    if report is None: limits.append("no verified player availability report")
    for side in ("home", "away"):
        t = game[side]; mine = [x for x in report or [] if x["team"] == t["abbr"]]; u = use.get(str(t["id"]))
        if any(weight(x["status"]) for x in mine) and not u: limits.append(f"no box scores to size {t['abbr']}'s absences")
        qb, skill, part = cost(mine, u); back = defense(mine, u); gone = sum(back.values()); more = max(0.0, gone - DEF_USUAL)
        q0, s0 = qb_margin(game), SKILL_BOWL if bowl(game) else SKILL_MARGIN; m = q0 * qb + s0 * skill + DEF_MARGIN * gone; low = -QB_TOTAL * qb - SKILL_TOTAL * max(0.0, skill - USUAL) - DEF_TOTAL * more; loss[side] = ((m + low) / 2, (m - low) / 2)
        for x in mine:
            q, y = part.get(x["player"], (0.0, 0.0)); pm = q0 * q + s0 * y; pl = -QB_TOTAL * q - SKILL_TOTAL * (max(0.0, skill - USUAL) * y / skill if skill else 0.0)
            z = back.get(x["player"], 0.0); pm += DEF_MARGIN * z; pl -= DEF_TOTAL * more * z / gone if gone else 0.0
            coverage = "usage_estimate" if q or y or z else "impact_not_quantified"
            why = ("regular quarterback; replacement-specific ability not estimated" if q else f"{y / weight(x['status']):.0%} of the team's rushing and receiving yards this season" if y else f"{z / weight(x['status']):.0%} of the team's tackles this season, counted lightly because tests found only a small effect" if z else "availability listed; no tested player-impact estimate for this role") + (f", counted at {weight(x['status']):.0%} because he may play" if (q or y or z) and weight(x["status"]) < 1 else "")
            rows.append({"team": t["abbr"], "player": x["player"], "status": "estimated" if pm >= .05 or (z and pm > 0) else "no_extra_adjustment", "offense_loss": round((pm + pl) / 2, 2), "defense_loss": round((pm - pl) / 2, 2), "reason": why, "coverage": coverage, "position": x.get("position"), "p_out": weight(x["status"])})
    uncovered = [r for r in rows if r["coverage"] == "impact_not_quantified"]
    if uncovered:
        limits.append(f"{len(uncovered)} listed players have no quantified impact (including roles not covered by QB/rushing/receiving usage). Zero extra adjustment is not evidence of zero impact; prior absences may already be in team ratings.")
    if any("regular quarterback;" in r["reason"] for r in rows):
        limits.append("QB absence estimate: his likely backup isn't known.")
    h, a = max(0.0, h0 - loss["home"][0] + loss["away"][1]), max(0.0, a0 - loss["away"][0] + loss["home"][1]); score = lambda x, y: {"home_score": round(x, 2), "away_score": round(y, 2)}
    return h - a, h + a, {"version": VERSION, "baseline": {**score(h0, a0), "margin_home": round(margin, 2), "total": round(total, 2)}, "adjusted": score(h, a), "margin_delta": round(h - a - margin, 2), "total_delta": round(h + a - total, 2),
                          "players": sorted(rows, key=lambda x: -x["offense_loss"] - x["defense_loss"]), "limitations": limits, "sd_extra": 0.0, "validated": False, "tested": True}
