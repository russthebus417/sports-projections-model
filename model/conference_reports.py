"""Official public conference availability reports, matched on game date and both schools."""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from models.college_availability import key
from price_watch import ET, when, write

URL = "https://app.hdintelligence.com/api/get-publish-public"
SPORTS = {"ncaaf": "Football", "ncaab": "Men's Basketball"}
NAMES = {"SEC":"SEC", "B10":"Big Ten", "ACC":"ACC", "BE":"Big East", "A10":"Atlantic 10", "CFP":"College Football Playoff"}
CONFERENCES = {"ncaaf": ("SEC","B10","ACC","CFP"), "ncaab": ("SEC","B10","ACC","BE","A10")}
ZONES = {"ET":ET, "CT":ZoneInfo("America/Chicago"), "PT":ZoneInfo("America/Los_Angeles"),
         "MT":ZoneInfo("America/Denver")}
MAX_AGE = {"ncaaf":timedelta(hours=96), "ncaab":timedelta(hours=36)}
STATUSES = {"out":"Out", "doubtful":"Doubtful", "probable":"Probable", "available":"Available",
            "questionable":"Questionable", "game time decision":"Game time decision"}


def fetch(conf, sport):
    # The same public viewer used at secsports.com/fbreports and /mbbreports.
    response = requests.post(URL, json={"sport": SPORTS[sport], "organization": conf, "conference": conf},
                             timeout=(3, 7))
    response.raise_for_status()
    return response.json()


def parse(payload, conf, sport, now):
    reports = []
    for event, raw in payload.items():
        if event.startswith("_") or not isinstance(raw, dict):
            continue
        try:
            kind = raw["ReportType"]
            if not kind or "pending" in kind.lower():
                continue
            pub = datetime.fromisoformat(raw["publishDate"]+"T"+raw["postedTime"])
            pub = pub.replace(tzinfo=ZONES[raw["conferenceTimeZone"]]).astimezone(timezone.utc)
            if not timedelta(0) <= now-pub <= MAX_AGE[sport]:
                continue
            day = raw["footer"]["date"]
            teams = []
            for team in raw["games"]:
                names = sorted({key(team.get(k)) for k in ("teamDisplayName","teamName")} - {""})
                people = []
                for row in team["rows"]:
                    status = STATUSES.get(str(row.get("status")).lower())
                    match = re.fullmatch(r"([A-Za-z/\-]*)\s*#\s*\d+\s+(.+)", row["name"].strip())
                    if status and match:
                        people.append([match[2].strip(), match[1].upper(), status])
                if names and people:
                    teams.append({"names":names, "people":people})
            if len(teams) == 2 and len(raw["games"]) == 2:
                reports.append({"event":event, "day":day, "published":pub.isoformat(), "kind":kind,
                                "conference":conf, "teams":teams})
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return reports


def refresh(cache, sport, now, get=fetch):
    """Fetch once per sport per run. Keep a short, explicitly dated fallback on errors."""
    if get is fetch and os.getenv("SPORTS_MODEL_OFFLINE") == "1":
        return []
    def one(conf):
        old = cache.get(conf, {})
        last = when(old.get("checked"))
        if last and timedelta(0) <= now-last < timedelta(minutes=5):
            return conf, old
        try:
            data = parse(get(conf, sport), conf, sport, now)
            return conf, {"checked":now.isoformat(), "reports":data}
        except Exception as exc:
            print(f"WARNING: {conf} {sport} availability unavailable ({type(exc).__name__})")
            return conf, old if last and timedelta(0) <= now-last < timedelta(minutes=30) else {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for conf, data in pool.map(one, CONFERENCES[sport]):
            cache[conf] = data
    return [{**r,"checked":data["checked"]} for data in cache.values() for r in data.get("reports", [])]


def archive(directory, sport, sources):
    """Store dated versions of public statuses, excluding images and redundant checks."""
    grouped = {}
    for report in sources:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", report["day"]):
            continue
        grouped.setdefault(report["day"], []).append(report)
    for day,reports in grouped.items():
        path = directory / "conference_history" / (sport+"-"+day+".json")
        versions = json.loads(path.read_text()) if path.exists() else {}
        for r in reports:
            history = versions.setdefault(r["conference"]+":"+r["event"], [])
            if not history or any(history[-1][k] != r[k] for k in ("kind","published","teams")):
                history.append(r)
        write(path,versions,indent=None)


def player_key(name):
    return key(re.sub(r"\s+(?:Jr|Sr|II|III|IV)\.?$", "", name, flags=re.I))


def later(row, published):
    """This player was reported out after the conference's report went up. A date that is only when we looked doesn't count."""
    said, posted = when(row.get("date")), when(published)
    looked = {when(c.get("checked_at")) for c in row.get("source_checks") or []}
    return bool(said and posted and said > posted and said not in looked
                and str(row.get("status", "")).lower() in ("out", "doubtful", "suspended", "inactive"))


def merge(games, reports, sources, sport, now):
    """Override secondary rows only for explicitly named players, and not with an older report. Never infer health from silence."""
    for g in games:
        if g["start"] <= now:
            continue
        day = g["start"].astimezone(ET).date().isoformat()
        sides = [g["away"], g["home"]]
        aliases = [{key(t.get(k)) for k in ("short","name","abbr")} - {""} for t in sides]
        matches = []
        for report in sources:
            if report["day"] != day or not timedelta(0) <= now-when(report["published"]) <= MAX_AGE[sport]:
                continue
            for pair in (report["teams"], report["teams"][::-1]):
                if all(s.intersection(t["names"]) for s,t in zip(aliases,pair)):
                    matches.append((report,pair))
        if len(matches) != 1:
            continue
        report, pair = matches[0]
        conf = report["conference"]
        label = NAMES[conf]+" · "+report["kind"]
        g["conference_report"] = {k:v for k,v in report.items() if k != "teams"}
        g["conference_report"]["label"] = label
        original = reports.get(g["id"], [])
        by_name = {(p["team"], player_key(p["player"])):p for p in original}
        for side, team in zip(sides, pair):
            for name, position, status in team["people"]:
                k = side["abbr"], player_key(name)
                old = by_name.get(k, {})
                if status != "Out" and later(old, report["published"]):
                    continue
                by_name.pop(k, None)
                if status == "Available":
                    continue
                by_name[k] = {"team":side["abbr"], "player":name, "position":position or old.get("position",""),
                              "status":status, "source":NAMES[conf], "report_kind":"official",
                              "detail":label, "date":report["published"], "report_timestamp":report["published"],
                              **{field:old[field] for field in ("starting_qb","replacement") if field in old}}
        reports[g["id"]] = list(by_name.values())
        # Explicitly available names must stay clear of subsequent secondary-feed joins.
        g["_reported"] = [(side["abbr"], player_key(n)) for side,t in zip(sides,pair) for n,_,_ in t["people"]]
