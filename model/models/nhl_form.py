"""Opponent-adjusted five-on-five recent xG; inputs strictly before game date."""
from datetime import datetime,date
from models.player_factor_context import finite,cap
import config

def recent_form(frame,team,ratings,lg5,before):
    cols={"team","situation","gameDate","gameId","opposingTeam","iceTime","flurryScoreVenueAdjustedxGoalsFor","flurryScoreVenueAdjustedxGoalsAgainst"}
    if not cols.issubset(frame.columns) or team not in ratings:return None
    rows=[]
    for r in frame[(frame.situation=="5on5") & (frame.team.astype(str).str.upper()==team)].to_dict("records"):
        try:
            raw=str(r["gameDate"])[:10].replace("-","")
            dt=datetime.strptime(raw,"%Y%m%d").date()
            if dt>=date.fromisoformat(before):continue
            opp=ratings.get(config.norm_nhl(str(r["opposingTeam"])))
            if not opp:continue
            sec,gf,ga=[float(r[k]) for k in ("iceTime","flurryScoreVenueAdjustedxGoalsFor","flurryScoreVenueAdjustedxGoalsAgainst")]
            if not all(finite(v) and v>=0 for v in (sec,gf,ga)) or not 1800<=sec<=3600:continue
            rate=3600/sec
            o=gf*rate-(opp["xga60"]-lg5)
            d=ga*rate-(opp["xgf60"]-lg5)
            if not -4<=o<=12 or not -4<=d<=12:continue
            rows.append((dt,str(r["gameId"]),sec,o,d))
        except (ValueError,TypeError,KeyError):continue
    rows.sort()
    if len(rows)<12 or len({r[1] for r in rows})!=len(rows) or len(rows)<ratings[team]["games"]-2:return None
    if (date.fromisoformat(before)-rows[-1][0]).days>7:return None
    last=[r for r in rows[-8:] if (date.fromisoformat(before)-r[0]).days<=24]
    if len(last)<6:return None
    weights=[r[2]*.5**((len(last)-1-i)/4) for i,r in enumerate(last)]
    def change(k):
        recent=sum(w*r[k] for w,r in zip(weights,last))/sum(weights)
        season=sum(r[2]*r[k] for r in rows)/sum(r[2] for r in rows)
        return round(cap(.35*(recent-season),.35),4)
    return {"off_delta60":change(3),"def_delta60":change(4),"recent_games":len(last),"season_games":len(rows),"last_date":rows[-1][0].isoformat()}

def recent_score_deltas(home,away):
    if not home or not away:return None
    return (cap(.86*(home["off_delta60"]+away["def_delta60"]),.30),
            cap(.86*(away["off_delta60"]+home["def_delta60"]),.30))
