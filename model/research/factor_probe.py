"""What past data exists for travel, referees, weather and scheduling. Prints only."""
import json, requests, pandas as pd, io
from data import advanced
from backtest import historical_data as H
S=requests.Session();S.headers["User-Agent"]="Mozilla/5.0"
def say(*a): print("PROP",*[str(x)[:1000] for x in a],flush=True)
def tr(name,f):
    try: say(name,f())
    except Exception as e: say(name,"ERR",repr(e)[:200])
g=advanced.nflverse_games();tr("nfl",lambda:(list(g.columns),len(g),g.groupby("season").referee.apply(lambda x:x.notna().mean()).tail(8).to_dict(),g.groupby("season").wind.apply(lambda x:x.notna().mean()).tail(8).to_dict()))
for n in ("nba","nhl","mlb"):
    def f(n=n):
        d=getattr(H,"load_multiseason_"+n)();return list(d.columns),len(d),str(d.iloc[-1].to_dict())
    tr(n,f)
def rel():
    out=[]
    for p in (1,2,3):
        r=S.get(f"https://api.github.com/repos/sportsdataverse/sportsdataverse-data/releases?per_page=100&page={p}",timeout=30)
        if r.ok: out+=[x["tag_name"] for x in r.json()]
    return [t for t in out if any(k in t for k in("offic","ref","game_info","venue","broadcast","travel","schedule"))],len(out)
tr("sdv releases",rel)
tr("mlb officials",lambda:(lambda j:(len(j["dates"]),json.dumps({k:v for k,v in j["dates"][0]["games"][0].items() if k in("officials","weather","venue","gameInfo","dayNight","seriesGameNumber")})[:900]))(S.get("https://statsapi.mlb.com/api/v1/schedule",params=dict(sportId=1,startDate="2025-06-01",endDate="2025-06-07",hydrate="officials,weather,venue(location,fieldInfo),gameInfo"),timeout=40).json()))
tr("nhl refs",lambda:json.dumps(S.get("https://api-web.nhle.com/v1/gamecenter/2025020100/right-rail",timeout=20).json().get("gameInfo"))[:500])
tr("nba refs espn",lambda:json.dumps(S.get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=401810100",timeout=20).json().get("gameInfo"))[:600])
tr("nba refs cdn",lambda:json.dumps(S.get("https://cdn.nba.com/static/json/liveData/boxscore/boxscore_0022500100.json",timeout=20).json()["game"].get("officials"))[:400])
tr("epl",lambda:(lambda c:(list(c.columns)[:30],c.Referee.nunique()))(pd.read_csv(io.BytesIO(S.get("https://www.football-data.co.uk/mmz4281/2526/E0.csv",timeout=30).content),encoding="latin-1")))
