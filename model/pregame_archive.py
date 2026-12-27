"""Keep the last published pregame analysis for finished-game pages. Display only."""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

FIELDS = ("proj", "how", "drivers", "context_chips", "injury_report", "scenarios",
          "availability_adjustment", "movement", "data_quality_badge",
          "data_quality_reasons", "model_weight", "total_probability_order")


def parse(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def load(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {}
    return json.loads(path.read_text())


def update(saved: dict, dashboards: list[dict], now: datetime) -> dict:
    games = dict((saved or {}).get("games") or {})
    for dash in dashboards:
        for g in ((dash or {}).get("slate") or []) + ((dash or {}).get("recent") or []):
            if not g.get("sport") or g.get("event_id") is None:
                continue
            start, captured = parse(g.get("start_utc")), parse(g.get("snapshot_captured_at"))
            if not start or not captured or captured >= start or captured > now:
                continue
            # Finished cards are only useful here when they retain their own pregame analysis.
            if (g.get("result") or any(w in str(g.get("status") or "").upper() for w in ("FINAL", "IN_PROGRESS"))) and not any(
                g.get(k) for k in ("how", "drivers", "injury_report", "context_chips", "availability_adjustment")
            ):
                continue
            proj = g.get("proj") or {}
            if not any(proj.get(k) is not None for k in ("margin_home", "total", "home_win_prob", "away_win_prob")):
                continue
            key = f"{g['sport']}:{g['event_id']}"
            old = games.get(key)
            if old:
                previous = parse(old.get("snapshot_captured_at"))
                if previous and previous > captured:
                    continue
                if previous == captured and g.get("result") and not g.get("how") and old.get("how"):
                    continue
            entry = {k: g[k] for k in FIELDS if k in g}
            entry.update({
                "sport": g["sport"], "event_id": g["event_id"], "start_utc": g["start_utc"],
                "snapshot_captured_at": g["snapshot_captured_at"],
                "away": (g.get("away") or {}).get("abbr"), "home": (g.get("home") or {}).get("abbr"),
                "markets": [{k: m[k] for k in ("market", "side_labels", "consensus", "model", "three_way", "total_probability_order") if k in m}
                            for m in g.get("markets") or [] if isinstance(m, dict)],
            })
            games[key] = entry
    cutoff = now - timedelta(days=14)
    kept = {}
    for key, entry in games.items():
        start = parse(entry.get("start_utc"))
        if start and start >= cutoff:
            kept[key] = entry
    return {"version": 1, "games": kept}


def history(ref: str, now: datetime, budget: float = 20.0) -> dict:
    """One-time recovery from published dashboard history, newest first."""
    saved: dict = {}
    began = time.monotonic()
    try:
        commits = subprocess.check_output(
            ["git", "rev-list", "--max-count=600", ref], text=True, stderr=subprocess.DEVNULL, timeout=10
        ).split()
    except (OSError, subprocess.SubprocessError):
        return saved
    if not commits:
        return saved
    proc = None
    try:
        proc = subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        for commit in commits:
            if time.monotonic() - began > budget:
                break
            proc.stdin.write((commit + ":dashboard.json\n").encode())
            proc.stdin.flush()
            header = proc.stdout.readline().decode().split()
            if len(header) != 3 or header[1] != "blob":
                continue
            raw = proc.stdout.read(int(header[2]))
            proc.stdout.read(1)
            try:
                saved = update(saved, [json.loads(raw)], now)
            except (ValueError, TypeError, AttributeError):
                continue
    except (OSError, ValueError):
        pass
    finally:
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.kill()
            proc.wait()
    return saved


def write(path: Path, saved: dict, result: dict):
    if result != saved:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
        tmp.replace(path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--previous", type=Path)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--backfill", help="Git ref to recover from when the archive does not exist yet")
    args = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    existing = {}
    saved = {"version": 1, "games": {}}
    if args.out_dir.exists():
        for f in sorted(args.out_dir.glob("*.json")):
            existing[f.stem] = load(f)
            saved["games"].update(existing[f.stem].get("games") or {})
    elif args.backfill:
        saved = history(args.backfill, now) or saved
    previous = {}
    if args.previous:
        try:
            previous = load(args.previous)
        except (OSError, ValueError):
            previous = {}
    result = update(saved, [previous, load(args.dashboard)], now)
    sports = {g["sport"] for g in result["games"].values()} | set(existing)
    for sport in sorted(sports):
        part = {"version": 1, "games": {k: g for k, g in result["games"].items() if g["sport"] == sport}}
        write(args.out_dir / (sport + ".json"), existing.get(sport, {}), part)
    print(f"Pregame analysis saved: {len(result['games'])} games")


if __name__ == "__main__":
    main()
