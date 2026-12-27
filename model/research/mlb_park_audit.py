"""Historical score-only MLB venue sensitivity, not the full live ensemble."""
import argparse,json
from pathlib import Path
from statistics import mean
from collections import defaultdict
from backtest.historical_data import load_mlb_historical
from models.elo import EloRatingEngine
from models.park_research import add_game, historical_factor, park_forecast

def audit(df):
    stats=defaultdict(list);season=None
    for (yr,day),group in df.groupby(["season","game_date"],sort=True):
        if season!=yr:
            base=EloRatingEngine("mlb");shadow=EloRatingEngine("mlb");coverage={};season=yr
        for _,r in group.iterrows():
            h,a=r["home_abbr"],r["away_abbr"]; pf,verified=historical_factor(r)
            if not verified:continue
            v=park_forecast(shadow,coverage,h,a)
            if not v:continue
            actual=float(r["home_score"]+r["away_score"])
            x={"existing":base.predict(h,a,park_factor=pf)["proj_total"],"park_neutral_training":v["total"],"no_today_park":base.predict(h,a,park_factor=1.)["proj_total"]}
            for bucket in ("all","extreme" if abs(pf-1)>=.05 else "other"):
                stats[(int(yr),bucket)].append((actual,x))
        for _,r in group.iterrows():
            base.update(r["home_abbr"],r["away_abbr"],float(r["home_score"]),float(r["away_score"]))
            add_game(shadow,coverage,r)
    out={}
    for (yr,bucket),rows in stats.items():
        out.setdefault(str(yr),{})[bucket]={"n":len(rows),"variants":{k:{"mae":round(mean(abs(v[k]-actual) for actual,v in rows),4),"bias":round(mean(v[k]-actual for actual,v in rows),4)} for k in ("existing","park_neutral_training","no_today_park")}}
    return out

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--through",default="2026-12-26")
    a=p.parse_args()
    df=load_mlb_historical((2024,2025,2026))
    df=df[df.game_date<=a.through]
    report={"version":"mlb_park_sensitivity_v1","through":a.through,"scope":"Retrospective Elo scoring only; same-day games held out until day ends. Current configured park factors are not point-in-time historical estimates. No odds, full structural model, or automatic promotion.","seasons":audit(df)}
    if not report["seasons"]:raise ValueError("No venue-verified eligible historical games")
    a.out.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
