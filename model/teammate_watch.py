"""Passive research. Keep news and prop observations on separate clocks, by game."""
import argparse
import json
import re
from pathlib import Path

from price_watch import when, write


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def snapshot(players):
    """Omit repeated game logs, retain per-book line and both prices."""
    return {name: {**{k: row[k] for k in ("team", "minutes", "sit") if k in row},
                   "stats": {stat: {k: m[k] for k in ("proj", "own", "line", "p_over", "books") if k in m}
                             for stat, m in row["stats"].items()}}
            for name, row in players.items()}


def news(state, card, info):
    at = when(card.get("snapshot_captured_at"))
    if not at or at >= when(state["start"]) or card.get("carried_snapshot") or card.get("result"):
        return
    if state.get("news_at") and when(state["news_at"]) >= at:
        return
    state["news_at"] = at.isoformat()
    teams = {card[s]["abbr"]: info.get(s) or card[s]["abbr"] for s in ("home", "away")}
    prior = state.setdefault("statuses", {})
    changes = []
    for row in card.get("injury_report") or []:
        team = teams.get(row.get("team"), row.get("team"))
        if not team or not row.get("player") or not row.get("status"):
            continue
        key = team + ":" + row["player"]
        previous = prior.get(key)
        prior[key] = row["status"]
        if previous != row["status"]:
            changes.append({"team": team, "player": row["player"], "from": previous, "to": row["status"],
                            "source": row.get("source"), "reported": row.get("report_timestamp") or row.get("date")})
    for abbr, lineup in (card.get("lineups") or {}).items():
        if not lineup.get("confirmed"):
            continue
        team = teams.get(abbr, abbr)
        starters = sorted(p["name"] for p in lineup["starters"])
        old = state.setdefault("lineups", {}).get(team)
        if starters != old:
            state["lineups"][team] = starters
            changes.append({"team": team, "starters": starters, "reported": lineup.get("at")})
    # Missing reports or players dropping off a report never imply a recovery.
    if changes:
        state.setdefault("events", []).append({"observed": state["news_at"], "changes": changes,
                                              "initial_report": not state.get("has_report")})
        state["has_report"] = True


def update(state, key, card, board, final):
    if final is not None:
        state["final"] = final
        return
    if not card or "final" in state:
        return
    info = board.get("game_info", {}).get(key, {})
    state.update(game=key, start=card["start_utc"])
    news(state, card, info)
    at = when(board.get("generated_at"))
    if not at or at >= when(state["start"]) or not info:
        return
    ticks = state.setdefault("observations", [])
    if ticks and at <= when(ticks[-1]["at"]):
        return
    # Each tick lists exactly the players observed. Unchanged rows point to
    # their previous version, so absent quotes cannot leak into the next tick.
    versions = state.setdefault("players", {})
    tick = {"at": at.isoformat(), "rows": {}, "missing": board.get("missing", [])}
    for player, row in snapshot(board.get("games", {}).get(key, {})).items():
        history = versions.setdefault(player, [])
        if not history or history[-1] != row:
            history.append(row)
        tick["rows"][player] = len(history)-1
    ticks.append(tick)
    for event in state.get("events", []):
        if when(event["observed"]) <= at and "after" not in event:
            event["after"] = len(ticks)-1
            before = [i for i, t in enumerate(ticks) if when(t["at"]) < when(event["observed"])]
            event["before"] = before[-1] if before else None
            for change in event["changes"]:
                change["teammates"] = sorted({p for i in (event["before"], event["after"]) if i is not None
                    for p, v in ticks[i]["rows"].items() if versions[p][v]["team"] == change["team"]
                    and p != change.get("player")})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    a = ap.parse_args()
    board = read(a.data_dir / "props.json")
    results = read(a.data_dir / "prop_results.json").get("games", {})
    cards = {f"{c['sport']}:{c['event_id']}": c for c in read(a.dashboard).get("slate", [])
             if c["sport"] in ("nba", "nfl", "nhl") and c.get("start_utc") and not c.get("result")}
    folder = a.data_dir / "teammate_watch"
    index = folder / "pending.json"
    pending = set(read(index))
    for key in sorted(pending | cards.keys()):
        if not re.fullmatch(r"(nba|nfl|nhl):[0-9]+", key):
            continue
        path = folder / (key.replace(":", "-") + ".json")
        state = read(path)
        final = results.get(key, {}).get("final")
        if key not in cards and final is None:
            if key not in results and state and when(board.get("generated_at")) and when(state["start"]) < when(board["generated_at"]):
                pending.discard(key)
            continue
        update(state, key, cards.get(key), board, final)
        write(path, state, indent=None)
        if "final" in state:
            pending.discard(key)
        else:
            pending.add(key)
    write(index, sorted(pending), indent=None)


if __name__ == "__main__":
    main()
