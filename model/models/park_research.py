"""Venue-verified historical park normalization for the MLB Elo scoring component only."""
import config
from models.elo import EloRatingEngine

def historical_factor(row):
    h=config.norm_mlb(str(row["home_abbr"]))
    if row.get("home_park_verified") == True and h in config.MLB_PARK_FACTORS:
        return config.MLB_PARK_FACTORS[h][0], True
    return 1.,False

def add_game(engine,coverage,row):
    pf,verified=historical_factor(row)
    h,a=(str(row[k]) for k in ("home_abbr","away_abbr"))
    for team in (h,a):
        n,ok=coverage.get(team,(0,0));coverage[team]=(n+1,ok+int(verified))
    engine.update(h,a,float(row["home_score"]),float(row["away_score"]),scoring_park_factor=pf)

def build_park_shadow(df):
    engine=EloRatingEngine("mlb");coverage={}
    for _,r in df.iterrows():add_game(engine,coverage,r)
    return engine,coverage

def park_forecast(engine,coverage,h,a):
    if h not in config.MLB_PARK_FACTORS:return None
    for team in (h,a):
        n,ok=coverage.get(team,(0,0))
        if n<10 or ok/n<.9:return None
    alt=engine.predict(h,a,park_factor=config.MLB_PARK_FACTORS[h][0])
    return {"total":round(float(alt["proj_total"]),6),"home_verified_ratio":round(coverage[h][1]/coverage[h][0],4),"away_verified_ratio":round(coverage[a][1]/coverage[a][0],4)}
