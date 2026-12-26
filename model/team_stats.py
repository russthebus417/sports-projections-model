"""Standings and scoring for every team, all four sports, from ESPN. Writes teams.json for the Stats page and game cards."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import config
from data import http
from price_watch import write

URL = "https://site.api.espn.com/apis/v2/sports/{}/standings"


def number(x):
    try:
        return float(str(x).replace("+", "").replace(",", ""))
    except ValueError:
        return None


def parse(j: dict) -> list[dict]:
    rows = []

    def walk(node, group):
        if "standings" in node:
            for e in node["standings"].get("entries") or []:
                s = {x.get("name") or x.get("type"): x.get("displayValue") for x in e.get("stats") or []}
                record = str(s.get("overall") or "").split(",")[0]
                played = sum(int(x) for x in record.split("-") if x.isdigit())
                scored, allowed = number(s.get("pointsFor")), number(s.get("pointsAgainst"))
                if not played or scored is None or allowed is None:
                    continue
                last = s.get("Last Ten Games")
                rows.append({"abbr": e["team"]["abbreviation"], "name": e["team"].get("displayName"), "group": group, "record": record,
                             "win_pct": round((int(record.split("-")[0]) + (0.5 * int(record.split("-")[2]) if record.count("-") == 2 else 0)) / played, 4),
                             "home": s.get("Home"), "road": s.get("Road"), "last10": last.split(",")[0] if last else None, "streak": s.get("streak"),
                             "scored": round(scored / played, 2), "allowed": round(allowed / played, 2), "played": played})
        for c in node.get("children") or []:
            walk(c, c.get("name") or group)
    walk(j, None)
    return sorted(rows, key=lambda r: (-r["win_pct"], r["allowed"] - r["scored"]))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    saved = json.loads(args.out.read_text()) if args.out.exists() else {}
    sports = saved.get("sports") or {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for sport in ("nfl", "nba", "nhl", "mlb"):
        try:
            rows = parse(http.get(URL.format(config.SPORTS[sport].espn_path), cache_seconds=600))
            if rows:
                sports[sport] = {"updated_at": now, "teams": rows}
            print(f"Team stats {sport}: {len(rows)} teams")
        except Exception as e:  # keep the last good copy for this sport
            print(f"WARNING: no {sport} team stats: {e!r}")
    write(args.out, {"generated_at": now, "sports": sports}, indent=None)


if __name__ == "__main__":
    main()
