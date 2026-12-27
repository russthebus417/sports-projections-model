"""Read-only live research input smoke check; never publishes forecasts."""
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import config
from data import advanced
from models.nba_lineup import build_history,expected_minutes
from models.player_factor_context import nba_split_ratings,nba_rotation_split,hockey_skater_rows
from models.nhl import NHLEngine

def main():
    today=datetime.now(ZoneInfo(config.LOCAL_TZ)).date().isoformat()
    report={"date":today}
    try:
        season=str(config.resolve_season("nba"))
        sy=int(season.split("-")[0])+1 if "-" in season else int(season)
        ratings=nba_split_ratings(advanced.nba_current_impact(sy),today)
        teams,players=advanced.nba_season_logs(sy)
        hist,_=build_history(teams,players,today)
        valid=sum(nba_rotation_split(h,expected_minutes(h,{}),ratings) is not None for h in hist.values())
        report["nba"]={"rated_players":len(ratings),"teams_with_split_coverage":valid,"ok":valid>0}
    except Exception as e:
        report["nba"]={"ok":False,"error":type(e).__name__}
    try:
        season=int(config.resolve_season("nhl"))
        skaters=hockey_skater_rows(advanced.moneypuck_skaters(season))
        engine=NHLEngine(season=season)
        ratings=engine._load_teams()
        sample=[t for t in ("PHI","BOS","COL") if t in ratings["teams"]]
        ready=[t for t in sample if engine._research_form(t,ratings,today)]
        report["nhl"]={"skater_teams":len(skaters),"sample_recent_teams":ready,"ok":len(skaters)>20 and len(ready)>0}
    except Exception as e:
        report["nhl"]={"ok":False,"error":type(e).__name__}
    print(json.dumps(report,indent=2))
    if not all(report[k]["ok"] for k in ("nba","nhl")):raise SystemExit(1)
if __name__=="__main__":main()
