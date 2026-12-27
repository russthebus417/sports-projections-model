"""Send phone alerts through ntfy for new price-watch flags.

The topic comes from the NTFY_TOPIC secret. It works like a password, so it is never printed, logged or saved.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from price_watch import when

URL = "https://ntfy.sh"
SITE = "https://russthebus417.github.io/sports-projections-model/"
ET = ZoneInfo("America/New_York")
MAX_SEPARATE = 3
SENT = "Sent {} alert(s)"


def pick(b):
    price = f"{round(b['price']):+d}"
    if b["market"] == "moneyline":
        return f"{b['side']} to win {price}"
    if b["market"] == "total":
        return f"{b['side'].title()} {b['line']:g} ({price})"
    return f"{b['side']} {b['line']:+g} ({price})" if b["line"] else f"{b['side']} PK ({price})"


def messages(flags, welcome, now):
    """Quiet from 11 PM to 8 AM Eastern: alerts still arrive, without sound."""
    hour = now.astimezone(ET).hour
    priority = 2 if hour >= 23 or hour < 8 else 4
    out = []
    if welcome:
        out.append({"title": "Alerts are on", "message": "You'll get one when a sportsbook's price is out of line with the others.", "priority": 3})
    live = [b for b in flags if when(b["start_utc"]) and when(b["start_utc"]) - now > timedelta(minutes=2)]
    live.sort(key=lambda b: -b.get("ev", 0))
    gain = lambda b: f", +{b['ev'] * 100:.1f}%" if "ev" in b else ", windy under" if b.get("kind") == "wind" else ", early total"
    why = lambda b: f"Pays {b['ev'] * 100:.1f}% more than {b['others']} other books say is fair." if "ev" in b else f"{b['wind']:.0f} mph wind forecast at kickoff. Skip it if the total has dropped." if b.get("kind") == "wind" else f"We project {b['ours']:g} and it opened at {b['open']:g}. Early total: skip it if the line has moved."
    if len(live) > MAX_SEPARATE:
        out.append({"title": f"{len(live)} plays to look at", "priority": priority,
                    "message": "\n".join(f"{pick(b)} at {b['book']}{gain(b)}" for b in live[:8]) + "\nUnproven, so track on paper. Check prices first."})
    else:
        for b in live:
            start = when(b["start_utc"]).astimezone(ET).strftime("%a %-I:%M %p ET")
            out.append({"title": f"{pick(b)} at {b['book']}", "priority": priority,
                        "message": f"{b['matchup']}, {start}. {why(b)} Unproven, so track on paper. Check the price first."})
    return [{**m, "click": SITE} for m in out]


def send(topic, items):
    ok = 0
    for m in items:
        for attempt in range(3):
            try:
                code = requests.post(URL, json={"topic": topic, **m}, timeout=15).status_code
            except requests.RequestException as e:
                code = type(e).__name__
            if code == 200:
                ok += 1
                break
            print(f"::warning::Alert not accepted ({code})")   # never print the reply: it can contain the topic
            if code in (400, 401, 403, 404):
                break
            time.sleep(3 * (attempt + 1))
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--outbox", type=Path, required=True)
    args = ap.parse_args(argv)
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic or not args.outbox.exists():
        print("Phone alerts are not set up" if not topic else "Nothing to send")
        return
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", topic):
        print("::warning::NTFY_TOPIC must be 16 to 64 letters, numbers, dashes or underscores. No alerts sent.")
        return
    box = json.loads(args.outbox.read_text())
    print(SENT.format(send(topic, messages(box["flags"], box["welcome"], datetime.now(timezone.utc)))))


if __name__ == "__main__":
    main()
