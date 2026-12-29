"""Official NBA game-specific injury reports. Fall back to ESPN if unavailable.

Publication time is distinct from the date an injury began. A missing or
unsubmitted report is never a declaration that the team is healthy.
"""
from __future__ import annotations

import os
import re
import subprocess
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
INDEX = "https://www.nba.com/players/injury-report"
URL_RE = re.compile(r"https://(?:ak-static\.cms\.nba\.com|official\.nba\.com)/referee/injury/Injury-Report_(\d{4}-\d{2}-\d{2}_\d{2}_\d{2}[AP]M)\.pdf")
HEADER = re.compile(r"Injury Report:\s*(\d{2}/\d{2}/\d{2})\s+(\d{1,2}:\d{2}\s+[AP]M)")
MATCHUP = re.compile(r"\b([A-Z]{2,3})@([A-Z]{2,3})\b")
DATE = re.compile(r"^\s*(\d{2}/\d{2}/\d{4})\b")
STATUS = {"Out", "Doubtful", "Questionable", "Probable", "Available"}
TEAMS = dict(zip(
    ("Atlanta Hawks|Boston Celtics|Brooklyn Nets|Charlotte Hornets|Chicago Bulls|Cleveland Cavaliers|Dallas Mavericks|Denver Nuggets|Detroit Pistons|Golden State Warriors|Houston Rockets|Indiana Pacers|LA Clippers|Los Angeles Lakers|Memphis Grizzlies|Miami Heat|Milwaukee Bucks|Minnesota Timberwolves|New Orleans Pelicans|New York Knicks|Oklahoma City Thunder|Orlando Magic|Philadelphia 76ers|Phoenix Suns|Portland Trail Blazers|Sacramento Kings|San Antonio Spurs|Toronto Raptors|Utah Jazz|Washington Wizards").split("|"),
    "ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS".split()))
TEAMS["Los Angeles Clippers"] = "LAC"
ALIASES = {"GS":"GSW", "NO":"NOP", "NY":"NYK", "SA":"SAS", "UTAH":"UTA", "WSH":"WAS", "BRK":"BKN"}


def abbr(s):
    return ALIASES.get(s, s)


def name_key(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "").casefold() if c.isalnum())


def report_links(html, now):
    """Accept only known official PDF URLs published within the past two hours."""
    eligible = {}
    for m in URL_RE.finditer(html):
        try:
            stamp = datetime.strptime(m.group(1), "%Y-%m-%d_%I_%M%p").replace(tzinfo=ET)
        except ValueError:
            continue
        if timedelta(0) <= now - stamp <= timedelta(hours=2):
            eligible[stamp] = m.group(0)
    return sorted(eligible.items(), reverse=True)


def parse_report(text, stamp, url):
    """Read pdftotext -layout output, maintaining game/team across page breaks."""
    headings = HEADER.findall(text)
    if not headings or any(datetime.strptime(" ".join(h), "%m/%d/%y %I:%M %p").replace(tzinfo=ET) != stamp for h in headings):
        raise ValueError("NBA report timestamp mismatch")
    reports = {}
    day = matchup = team = None
    for line in text.splitlines():
        if HEADER.search(line) or "Game Date" in line or re.match(r"\s*Page \d+ of \d+", line):
            continue
        d = DATE.search(line)
        if d:
            day = datetime.strptime(d.group(1), "%m/%d/%Y").date()
            matchup = team = None
        m = MATCHUP.search(line)
        if m:
            matchup = tuple(abbr(x) for x in m.groups())
            team = None
        columns = re.split(r"\s{2,}", line.strip())
        for col in columns:
            if col in TEAMS:
                team = TEAMS[col]
        if not day or not matchup or team not in matchup:
            continue
        key = (day, *matchup, team)
        if "NOT YET SUBMITTED" in line.upper():
            reports[key] = None
            continue
        if "NO INJURIES TO REPORT" in line.upper():
            reports[key] = []
            continue
        for i, col in enumerate(columns):
            if col not in STATUS or i == 0 or "," not in columns[i-1]:
                continue
            last, first = columns[i-1].split(",", 1)
            if not first.strip() or not last.strip():
                continue
            reason = " ".join(columns[i+1:])
            if key not in reports or reports[key] is None:
                reports[key] = []
            reports[key].append({
                "player": f"{first.strip()} {last.strip()}",
                "status": col, "detail": reason, "source": "nba_official",
                "report_timestamp": stamp.isoformat(), "source_url": url,
            })
            break
    if not reports or not any(rows for rows in reports.values()):
        raise ValueError("NBA report contained no recognizable player rows")
    return reports


def fetch(now):
    """One current report per slate; never use stale cached injury data."""
    if os.getenv("SPORTS_MODEL_OFFLINE") == "1":
        return {}
    from data import http
    html = http.get(INDEX, as_json=False, timeout=8).decode("utf-8", errors="replace")
    for stamp, url in report_links(html, now)[:2]:
        try:
            pdf = http.get(url, as_json=False, timeout=8)
            if not pdf.startswith(b"%PDF") or len(pdf) > 5_000_000:
                continue
            text = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf,
                                  capture_output=True, check=True, timeout=10).stdout.decode("utf-8")
            return parse_report(text, stamp, url)
        except (OSError, ValueError, subprocess.SubprocessError, http.FetchError):
            continue
    return {}


def merge_game(game, injuries, reports):
    """Match scheduled date and both teams; explicit official statuses win.

    Keep ESPN-only players rather than guessing at missing/partial PDF rows.
    Retain the ESPN injury onset date when the official status is unchanged.
    """
    day = game.start_utc.astimezone(ET).date()
    away, home = abbr(game.away.abbr), abbr(game.home.abbr)
    coverage = {}
    for side in (game.away, game.home):
        official = reports.get((day, away, home, abbr(side.abbr)))
        if official is None or any(
            datetime.fromisoformat(row["report_timestamp"]) >= game.start_utc for row in official
        ):
            coverage[side.abbr] = "unavailable"
            continue
        coverage[side.abbr] = "submitted"
        merged = {name_key(x.get("player")): dict(x) for x in injuries.get(side.abbr, []) if x.get("player")}
        for row in official:
            k = name_key(row["player"])
            old = merged.get(k, {})
            # Two-way/assignment entries do not establish a rotation absence.
            if not old and row["detail"].lower().startswith("g league"):
                continue
            updated = {**old, **row}
            if old.get("status") != row["status"]:
                updated.pop("date", None)
            merged[k] = updated
        injuries[side.abbr] = list(merged.values())
    return coverage
