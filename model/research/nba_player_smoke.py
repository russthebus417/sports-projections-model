"""Real-source schema and identity smoke test; synthetic historical forecast, not live evidence."""
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo

from data.advanced import nba_season_logs
import standalone_nba_players as P
import config


def main():
    year=config.resolve_season_end_year("nba")
    print("Checking real NBA team and skater logs for",year,flush=True)
    b=P.BoxScores(*nba_season_logs(year))
    for (day,away,home),candidates in sorted(b.fixtures.items(),reverse=True):
        if len(candidates)!=1 or not all(candidates[0]["boxes"].values()):continue
        if not all(b.history(t,day) for t in (away,home)):continue
        # This is a fixture exercise with fabricated capture time, not a
        # historical prediction or evidence of actual pregame availability.
        start=datetime.fromisoformat(day+"T20:00:00").replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
        now=start-timedelta(hours=1)
        key="nba:source-smoke"
        dashboard={"meta":{"automation":{"mode":"standalone"}},"slate":[{
            "sport":"nba","event_id":"source-smoke","start_utc":start.isoformat(),
            "snapshot_captured_at":(now-timedelta(minutes=10)).isoformat(),"status":"STATUS_SCHEDULED",
            "away":{"abbr":away},"home":{"abbr":home},"injury_report":[],"markets":[]}]}
        official={"games":{key:{"start_utc":start.isoformat(),"teams":[away,home]}}}
        state=P.update(dashboard,{},official,{year:b},now)
        if key not in state["games"]:continue
        official["games"][key]["result"]={t:candidates[0][t] for t in ("away","home")}
        state=P.update({"meta":{"automation":{"mode":"standalone"}}},state,official,{year:b},start+timedelta(hours=5))
        assert "final" in state["games"][key], "complete final box did not grade"
        s=P.summarize(state)["versions"][P.VERSION+":first"]
        assert s["graded_games"]==1 and s["player_games"]>=10
        print(f"Real-source smoke PASSED: {day}, {away}@{home}, {s['player_games']} player rows; simulated capture only.",flush=True)
        return
    raise RuntimeError("No complete real fixture with adequate prior history")


if __name__=="__main__":
    main()
