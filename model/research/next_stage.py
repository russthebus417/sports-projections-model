"""Research-only closing odds, lag-aware soccer xG and player-specific CFB QB benchmark."""
from __future__ import annotations
import argparse
from collections import defaultdict, deque
from datetime import date, timedelta
import io
import json
import math
from pathlib import Path
import re
import unicodedata

import numpy as np
import pandas as pd
from research.extended_sports_audit import (
    UFC_URL, CFB_PBP, download, probability_metrics, ufc_replay, sigmoid, norm,
    cfb_box, cfb_features, CFB_COLS, idstr, Club, close_1x2,
    FOOTBALL_URL, LEAGUE_CODES,
)

ODDS_URL = "https://raw.githubusercontent.com/AnthonyOlakangil/fightline-ml/main/data/raw/odds_snapshot_2026-10-09/odds_master.parquet"
XG_URL = "https://raw.githubusercontent.com/ddzyx/xgmind-football-xg-dataset/main/data/european_football_xg_matches.parquet"
CURRENT_XG_URL = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data/{league}/results_2627.csv"
XG_LAGS = 30
LEAGUES_XG = {"EPL":("Premier League","England","ENG_1_premier-league"),"La Liga":("La Liga","Spain","ESP_1_la-liga"),
              "Serie A":("Serie A","Italy","ITA_1_serie-a"),"Bundesliga":("Bundesliga","Germany","GER_1_bundesliga"),
              "Ligue 1":("Ligue 1","France","FRA_1_ligue-1")}
UFC_KEYS = ["record_proxy","record_defense","record_elo_defense","elo","closing"]

def namekey(v):
    v=unicodedata.normalize("NFKD",str(v).casefold())
    return "".join(c for c in v if c.isascii() and c.isalnum())

def american(v):
    try:
        x=float(v)
        if not math.isfinite(x) or abs(x)<100:return None
        return 100/(100+x) if x>0 else -x/(100-x)
    except (ValueError,TypeError):return None

def ufc_odds_match(rows, odds):
    """Exact date and unordered normalized names; reject duplicate/ambiguous records."""
    table=defaultdict(list)
    for r in odds.to_dict("records"):
        d=pd.to_datetime(r["date"],errors="coerce")
        a,b=namekey(r["R_fighter"]),namekey(r["B_fighter"])
        pa,pb=american(r["R_odds"]),american(r["B_odds"])
        if pd.isna(d) or not a or not b or a==b or pa is None or pb is None:continue
        table[(str(d.date()),tuple(sorted((a,b))))].append({a:pa/(pa+pb),b:pb/(pa+pb)})
    matched=[]
    for r in rows:
        a,b=map(namekey,r["fighters"])
        matches=table.get((r["day"],tuple(sorted((a,b)))),[])
        if a!=b and len(matches)==1:
            matched.append({**r,"closing":[matches[0][a],matches[0][b]]})
    return matched

def load_ufc(through, return_state=False):
    files=[pd.read_csv(io.BytesIO(download(UFC_URL.format(name=n)))) for n in
           ("ufc_event_details","ufc_fight_results","ufc_fight_stats")]
    return ufc_replay(*files,through,return_state=return_state)

def ufc_market(through):
    rows=load_ufc(through)
    odds=pd.read_parquet(io.BytesIO(download(ODDS_URL)))
    joined=ufc_odds_match(rows,odds)
    if len(joined)<100:raise ValueError("Too few exact closing odds matches")
    return {"scope":"Exact date and names, UFCStats chronological model vs archived two-sided closing moneylines (book and timestamp not directly supplied; archive maintainer crosschecked closing provenance). No wager returns or full production profile comparison.",
            "odds_source":ODDS_URL,"latest_matched":max(r["day"] for r in joined),
            "matched":len(joined),"eligible":len(rows),
            "paired_defense_history":probability_metrics([r for r in joined if r["defense_ready"]],UFC_KEYS),
            "by_year":{str(y):probability_metrics([r for r in joined if r["year"]==y and r["defense_ready"]],UFC_KEYS)
                       for y in sorted({r["year"] for r in joined if r["year"]>=2018})}}

def league_rows(raw,code,through):
    name,country,_=LEAGUES_XG[code]
    d=raw[(raw.league==name)&(raw.country==country)].copy()
    d["day"]=pd.to_datetime(d.match_date,errors="coerce").dt.date
    d=d.dropna(subset=["day","home_score","away_score","xg_home","xg_away","home_team","away_team"])
    d=d[(d.day<=through)&d.xg_home.between(0,10)&d.xg_away.between(0,10)]
    return d.drop_duplicates(["day","home_team","away_team"],keep=False).sort_values("day")

def league_forecast(h,a,lg):
    from soccer import score_matrix
    lh=float(np.clip(lg["home_xg"]*math.exp(h.attack+a.defense),.35,3.8))
    la=float(np.clip(lg["away_xg"]*math.exp(a.attack+h.defense),.25,3.4))
    g=np.asarray(score_matrix(lh,la))
    return [float(np.tril(g,-1).sum()),float(np.trace(g)),float(np.triu(g,1).sum())],lh,la

def update_rate(h,a,obs_h,obs_a,lh,la):
    eh=.035*float(np.clip(obs_h-lh,-3,3));ea=.035*float(np.clip(obs_a-la,-3,3))
    h.attack=float(np.clip(.99*h.attack+eh,-.8,.8));a.defense=float(np.clip(.99*a.defense+eh,-.8,.8))
    a.attack=float(np.clip(.99*a.attack+ea,-.8,.8));h.defense=float(np.clip(.99*h.defense+ea,-.8,.8))

def lag_replay(d,lg,through,return_state=False):
    """Compare same recent goals histories with xG available only 30 days later."""
    goals=defaultdict(Club); xg=defaultdict(Club); pending=deque(); rows=[]
    xg_counts=defaultdict(int)
    def release(before):
        while pending and pending[0][0]+timedelta(days=XG_LAGS)<before:
            _,hn,an,hg,ag=pending.popleft()
            h,a=xg[hn],xg[an]; _,lh,la=league_forecast(h,a,lg)
            update_rate(h,a,hg,ag,lh,la)
            xg_counts[hn]+=1;xg_counts[an]+=1
    for day,group in d.groupby("day",sort=True):
        release(day)
        changes=[]
        for r in group.to_dict("records"):
            hn,an=namekey(r["home_team"]),namekey(r["away_team"])
            if not hn or not an or hn==an:continue
            h,a=goals[hn],goals[an]
            gp,lh,la=league_forecast(h,a,lg)
            xp,_,_=league_forecast(xg[hn],xg[an],lg)
            # Blending separate recent-goals and delayed-xG probabilities avoids
            # treating an unavailable xG observation as a zero or as actual goals.
            combined=[.5*g+.5*x for g,x in zip(gp,xp)]
            hg,ag=int(r["home_score"]),int(r["away_score"])
            if min(h.gp,a.gp)>=5 and min(xg_counts[hn],xg_counts[an])>=5:
                rows.append({"day":str(day),"season":int(r["season_year"]),"actual":0 if hg>ag else 2 if hg<ag else 1,
                             "goals":gp,"delayed_xg":xp,"tandem":combined})
            changes.append((hn,an,hg,ag,lh,la,float(r["xg_home"]),float(r["xg_away"])))
        for hn,an,hg,ag,lh,la,xh,xa in changes:
            h,a=goals[hn],goals[an];update_rate(h,a,hg,ag,lh,la)
            h.gp+=1;a.gp+=1;h.last=a.last=day
            pending.append((day,hn,an,xh,xa))
    release(through+timedelta(days=1))
    return (rows,goals,xg,xg_counts) if return_state else rows

def soccer_lag(through):
    from soccer import LEAGUES
    raw=pd.read_parquet(io.BytesIO(download(XG_URL)))
    result={};all_rows=[]
    for code,(name,country,slug) in LEAGUES_XG.items():
        lg=next(x for x in LEAGUES if x["code"]==code)
        d=league_rows(raw,code,through)
        rows=lag_replay(d,lg,through);all_rows.extend(rows)
        fresh={"status":"not_checked"}
        try:
            f=pd.read_csv(io.BytesIO(download(CURRENT_XG_URL.format(league=slug))))
            valid=f[["home_xg","away_xg"]].apply(pd.to_numeric,errors="coerce").apply(lambda c:c.between(0,10)).all(axis=1)
            fresh={"matches":len(f),"paired_xg":int(valid.sum()),"latest":str(f.date.max()),
                   "coverage":round(float(valid.mean()),4) if len(f) else 0}
        except Exception as exc:fresh={"status":"unavailable","error":type(exc).__name__}
        result[code]={"archive_matches":len(d),"archive_latest":str(d.day.max()),"current_feed":fresh,
                      "paired":probability_metrics(rows,["goals","delayed_xg","tandem"])}
    if not all_rows:raise ValueError("No usable delayed-xG comparisons")
    return {"scope":"Provider-reported xG (not independently shot-verified), free archive explicitly delayed 30 days; each past match xG becomes eligible only after delay. Same available archive fixture cohort, no closing-odds comparison. Newer incomplete feed measured, not used to fill missing xG.",
            "source":XG_URL,"current_source":CURRENT_XG_URL,
            "by_league":result,"by_season":{str(y):probability_metrics([r for r in all_rows if r["season"]==y],["goals","delayed_xg","tandem"]) for y in sorted({r["season"] for r in all_rows})}}

QB_COLS=CFB_COLS+["passer_player_id","passer_player_name"]

def qb_boxes(plays):
    d=plays.drop_duplicates(["game_id","game_play_number"]).copy()
    truth=lambda col:d[col].astype(str).str.lower().isin(["true","1","1.0"])
    d=d[truth("pass") & ~truth("kneel_down") & (d.period<=4) & d.wp_before.between(.10,.90)
        & ~d.cleaned_text.fillna("").str.contains(r"\bspik(?:e|ed|es|ing)\b",case=False,regex=True)]
    d=d.dropna(subset=["game_id","pos_team_id","def_pos_team_id","passer_player_id","EPA"]).copy()
    d["gid"]=d.game_id.map(idstr);d["team"]=d.pos_team_id.map(idstr);d["opp"]=d.def_pos_team_id.map(idstr);d["qb"]=d.passer_player_id.map(idstr)
    d=d[~d.qb.isin(["0","-1","nan",""])]
    d["EPA"]=pd.to_numeric(d.EPA,errors="coerce")
    return d.dropna(subset=["EPA"]).groupby(["gid","team","opp","qb"],as_index=False).agg(epa=("EPA","mean"),n=("EPA","size"))

def qb_features(games, boxes):
    """QB inference only from previous same-season pass leader; transfers retain player history."""
    lookup={k:g.to_dict("records") for k,g in boxes.groupby(["gid","team"])}
    hist=defaultdict(lambda:[0.,0.]); opp=defaultdict(lambda:[0.,0.]); team=defaultdict(lambda:[0.,0.])
    league=[0.,0.]; starter={}; rows=[]
    def rate(s,base,prior):return (s[0]+base*prior)/(s[1]+prior)
    def add(s,v,n):s[0]=s[0]*.94+v*n;s[1]=s[1]*.94+n
    for season,sg in games.groupby("season",sort=True):
        starter.clear() # never assume same QB after offseason
        for table in (hist,opp,team):
            for v in table.values():v[0]*=.5;v[1]*=.5
        for day,dg in sg.groupby("day",sort=True):
            changes=[]
            mu=rate(league,0.,120)
            def estimate(t):
                qb=starter.get(t);base=rate(team[t],mu,100)
                if qb is None or hist[qb][1]<30:return 0.,0.
                # Individual value relative to team's historical passing rating.
                return rate(hist[qb],mu,80)-base,hist[qb][1]
            for r in dg.itertuples(index=False):
                h,a,gid=idstr(r.h),idstr(r.a),idstr(r.gid)
                hv,hn=estimate(h);av,an=estimate(a)
                rows.append({"gid":gid,"qb_diff":hv-av,"qb_sum":hv+av,"qb_ready":min(hn,an)>=30,
                             "qb_h":starter.get(h),"qb_a":starter.get(a)})
                for t,o in ((h,a),(a,h)):
                    b=lookup.get((gid,t),[])
                    if not b:continue
                    # Infer next game's starter only for a decisive competitive pass leader.
                    leader=max(b,key=lambda x:x["n"]);total=sum(x["n"] for x in b)
                    who=leader["qb"] if leader["n"]>=10 and leader["n"]>=.6*total else None
                    for x in b:
                        allowance=rate(opp[o],mu,120)
                        value=float(np.clip(x["epa"]-(allowance-mu),-2,2))
                        changes.append((t,o,x["qb"],value,x["epa"],int(x["n"]),who))
            for t,o,q,adjusted,raw,n,who in changes:
                add(hist[q],adjusted,n);add(team[t],adjusted,n);add(opp[o],raw,n);add(league,raw,n)
                starter[t]=who
    return pd.DataFrame(rows)

def qb_audit(through):
    from models import college_rating as C
    from research.college_tournament import ridge,metrics,mse,paired_ci,attach_market
    gs=[];bs=[];qs=[];coverage={}
    for y in range(2022,min(2026,through.year)+1):
        print("CFB QB loading",y,flush=True)
        g=C.tidy("ncaaf",pd.read_csv(C.FILES["ncaaf"].format(season=y),low_memory=False))
        g=g[g.day<=str(through)]
        plays=pd.read_parquet(CFB_PBP.format(season=y),columns=QB_COLS)
        b=cfb_box(plays);q=qb_boxes(plays)
        b=b[b.gid.isin(g.gid)];q=q[q.gid.isin(g.gid)]
        gs.append(g);bs.append(b);qs.append(q)
        coverage[str(y)]={"games":len(g),"qb_game_team_rows":int(q[["gid","team"]].drop_duplicates().shape[0]),"pass_snaps":int(q.n.sum())}
    g=pd.concat(gs,ignore_index=True);w,_=C.walk("ncaaf",g)
    f=cfb_features(g,pd.concat(bs,ignore_index=True));q=qb_features(g,pd.concat(qs,ignore_index=True))
    d=w.merge(f,on="gid",validate="one_to_one").merge(q,on="gid",validate="one_to_one")
    d=d[d.own & (d.epa_history>=2) & d.qb_ready].copy()
    d["margin"]=d.hs-d.as_;d["total"]=d.hs+d.as_
    market_error=None
    try:d,matched=attach_market("ncaaf",d)
    except Exception as exc:matched=0;market_error=str(exc)
    train=d[d.season<=2024];dev=d[d.season==2025];test=d[d.season==2026]
    if min(len(train),len(dev),len(test))<50:raise ValueError("Too few quarterback-ready rows")
    result={"scope":"Historical inferred starter (previous game's competitive-pass leader), player EPA shrunk to league and compared with opponent-adjusted team passing efficiency; cannot infer confirmed current starter or actual injury changes. Same cohort for all candidates, upstream EPA estimated retrospectively.",
            "source":CFB_PBP,"coverage":coverage,"train_n":len(train),"validation_n":len(dev),"holdout_n":len(test),"market_matches":matched,"market_error":market_error}
    basecols=[c for c in d if c.startswith(("efficiency_","pace_","context_")) and train[c].std()>1e-8]
    for target,base,closing in (("margin","pm","cm"),("total","pt","ct")):
        out={"baseline":metrics(test[target],test[base])}
        for name,cols in (("team_efficiency",basecols),("team_plus_qb",basecols+["qb_diff","qb_sum"])):
            best=None
            for lam in (.01,.1,1.):
                dp,tp=ridge(train,dev,test,cols,target,base,lam)
                for weight in (.25,.5,.75,1.):
                    p=dev[base].to_numpy()+weight*(dp-dev[base].to_numpy());f=test[base].to_numpy()+weight*(tp-test[base].to_numpy())
                    err=mse(dev[target],p)
                    if best is None or err<best[0]:best=(err,p,f,lam,weight)
            _,p,f,lam,weight=best
            out[name]={"settings":{"ridge":lam,"weight":weight},"validation":metrics(dev[target],p),"holdout":metrics(test[target],f),
                       "gain_ci":paired_ci(test.day,test[target],f,test[base])}
            if closing in test:
                m=test[closing].notna().to_numpy()
                if m.any():
                    out[name]["paired_closing"]={"closing":metrics(test[target].to_numpy()[m],test[closing].to_numpy()[m]),
                                                  "challenger":metrics(test[target].to_numpy()[m],f[m]),"baseline":metrics(test[target].to_numpy()[m],test[base].to_numpy()[m])}
        result[target]=out
    return result

AUDITS={"ufc_market":ufc_market,"soccer_lag":soccer_lag,"ncaaf_qb":qb_audit}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--sport",required=True,choices=AUDITS);p.add_argument("--through",type=date.fromisoformat,default=date.today());p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    result={"research_only":True,"sport":a.sport,"through":str(a.through),**AUDITS[a.sport](a.through)}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,allow_nan=False,indent=2)+"\n")
    print(json.dumps(result,allow_nan=False,indent=2))
if __name__=="__main__":main()
