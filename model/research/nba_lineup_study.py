"""NBA lineup study: does measuring who is playing make the model better, and does it beat the market?

Team strength comes from two places: past results, and the players expected to play tonight. Expected minutes use
recent minutes and the official injury report as published before tip-off. Player ratings are the ones available on
the day. Coefficients are fitted on games before the test window.
"""
import json
from datetime import date, timedelta
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
from backtest import historical_data as H
from data import advanced
from markets.odds import american_to_decimal
from models.elo import EloRatingEngine
from research.edge_study import boot, expit, ll, logit

ET = ZoneInfo("America/New_York")
CUT = "2026-03-16"


def load():
    g = H.load_multiseason_nba(); g = g[g.season_end >= 2023].copy(); g["game_id"] = g.game_id.astype(int)
    ys = range(2023, 2028)
    logs = pd.concat([advanced.nba_player_game_logs(y)[["player_id", "team_abbreviation", "game_id", "game_date", "min"]] for y in ys])
    imp = pd.concat([advanced.nba_current_impact(y)[["player_id", "as_of", "current_impact"]] for y in ys])
    inj = pd.concat([advanced.nba_injury_report_archive(y)[["report_datetime", "game_date", "team_id", "current_status", "person_id", "game_id"]] for y in ys])
    return g, logs, imp, inj

MISS={'Out':1.,'Doubtful':.75,'Questionable':.5,'Probable':.1,'Available':0.}
REPL=-2.5
def build(lead_min=30):
    g,logs,imp,inj=load()
    norm=lambda a:H.norm_team('nba',str(a)); logs['team']=logs.team_abbreviation.map(norm); logs=logs[logs['min']>0]
    gm={k:list(zip(v.player_id,v['min'])) for k,v in logs.groupby(['game_id','team'])}
    imp=imp.sort_values('as_of'); IA={p:(v.as_of.values.astype(str),v.current_impact.values) for p,v in imp.groupby('player_id')}
    def impact(p,d):
        x=IA.get(p)
        if x is None: return REPL
        i=np.searchsorted(x[0],d,side='right')-1
        return float(x[1][i]) if i>=0 else REPL
    tids=dict(zip(g.team_id_home,g.abbr_home)); tids.update(dict(zip(g.team_id_away,g.abbr_away)))
    inj=inj.dropna(subset=['game_id','current_status']); inj['game_id']=inj.game_id.astype(int); IJ={k:v for k,v in inj.groupby('game_id')}
    elo=EloRatingEngine('nba'); hist={}; season=None; rows=[]
    outsince={}   # player -> date first listed out (for the current live rule)
    for r in g.sort_values(['game_date','game_id']).to_dict('records'):
        d=str(r['game_date'])[:10]; h,a=r['abbr_home'],r['abbr_away']; hs,as_=float(r['pts_home']),float(r['pts_away']); gd=date.fromisoformat(d)
        if r['season_end']!=season:
            if season: elo.regress_for_new_season(r['season_end'])
            hist={}; season=r['season_end']; outsince={}
        tip=pd.Timestamp(r['scheduled_start_utc']).tz_convert(ET).tz_localize(None)-timedelta(minutes=lead_min) if r.get('scheduled_start_utc') else None
        rep=IJ.get(r['game_id']); st={h:{},a:{}}; has=False
        if rep is not None and tip is not None:
            t=rep.report_datetime.values.astype(str); lim=tip.isoformat()
            ok=rep[t<=lim]
            if len(ok):
                last=ok[ok.report_datetime==ok.report_datetime.max()]; has=True
                for x in last.to_dict('records'):
                    if x['person_id']==x['person_id'] and tids.get(x['team_id']) in st: st[tids[x['team_id']]][int(x['person_id'])]=x['current_status']
        f={}
        if len(hist.get(h,[]))>=4 and len(hist.get(a,[]))>=4:
            for s,t in (('h',h),('a',a)):
                H_=hist[t]; n=len(H_); net=np.array([x['net'] for x in H_]); hl=.5**(np.arange(n)[::-1]/15)
                flat=net.mean()*n/(n+12.5); recent=(net*hl).sum()/hl.sum()
                # expected minutes: how much each player plays when he plays, and how often he has been in the rotation
                P={}
                for k,x in enumerate(H_):
                    w=.5**((n-1-k)/8)
                    for p,m in x['min']: 
                        q=P.setdefault(p,[0.,0.,0]); q[0]+=w*m; q[1]+=w; q[2]=k
                def lineup(avail):
                    e={}
                    for p,(wm,ww,lastk) in P.items():
                        mp=wm/ww; miss=n-1-lastk
                        listed=st[t].get(p)
                        rot=1. if listed in('Available','Probable','Questionable','Doubtful') or miss==0 else (.75 if miss==1 else .4 if miss<=3 else .1 if miss<=8 else 0.)
                        if avail=='report': rot*=1-MISS.get(listed,0.)
                        e[p]=mp*rot
                    tot=sum(e.values())
                    if tot<=0: return None
                    need=240.
                    for _ in range(4):
                        k=need/sum(e.values()); e={p:min(38. if m>25 else m*1.6+4 if m>0 else 0,m*k) for p,m in e.items()}
                        if abs(sum(e.values())-need)<1: break
                    short=max(0,240-sum(e.values()))
                    return e,(sum(m*impact(p,d) for p,m in e.items())+short*REPL)/48
                act=gm.get((r['game_id'],t))
                past=np.array([sum(m*impact(p,d) for p,m in x['min'])/48 for x in H_])
                usual_f=past.mean(); usual_r=(past*hl).sum()/hl.sum()
                R=lineup('report'); base=R[1] if R else usual_f
                A=sum(m*impact(p,d) for p,m in act)/48*240/max(1,sum(m for _,m in act)) if act else base
                # today's live rule: fixed subtraction, discounted by days on the report
                pen=0.
                for p,s0 in st[t].items():
                    mp=MISS.get(s0,0)
                    if mp<=0 or p not in P: continue
                    days=(gd-outsince.get(p,gd)).days; baked=.25 if days>=14 else .6 if days>=7 else 1.
                    allm=[dict(x['min']).get(p) for x in H_]; allm=[m for m in allm if m]
                    pen+=mp*baked*max(0,min(7.5,(impact(p,d)-REPL)*np.mean(allm)/48))
                last=H_[-1]['d']; rest=(gd-last).days-1; g3=sum(1 for x in H_ if 1<=(gd-x['d']).days<=3)
                f[s]=dict(flat=flat,recent=recent,usual=.75*usual_f+.25*usual_r,lineup=base,actual=A,pen=min(12,pen),b2b=float(rest==0),t34=float(g3>=2 and rest!=0),rest=min(rest,3),pace=np.mean([x['pace'] for x in H_]),off=np.mean([x['off'] for x in H_]),df=np.mean([x['df'] for x in H_]))
            e=elo.predict(h,a)
            rows.append(dict(game_id=r['game_id'],date=d,season=season,home=h,away=a,margin=hs-as_,total=hs+as_,elo=float(e['proj_margin']),elo_t=float(e['proj_total']),has=has,playoff=bool(r['is_playoff']),**{f'{s}_{k}':v for s in f for k,v in f[s].items()}))
        for t in (h,a):
            for p,s0 in st[t].items():
                if s0=='Out': outsince.setdefault(p,gd)
                else: outsince.pop(p,None)
        elo.update(h,a,hs,as_)
        for t,x,y,hm in ((h,hs,as_,1),(a,as_,hs,-1)):
            hist.setdefault(t,[]).append(dict(d=gd,net=100*(x-y)/r['pace']-hm*2.,pace=r['pace'],off=100*x/r['pace'],df=100*y/r['pace'],min=gm.get((r['game_id'],t),[])))
    return pd.DataFrame(rows)

def market(df):
    odds = H.fetch_action_network_dates("nba", sorted({d for d in df.date if d >= "2023-10-01"}), max_workers=8)
    def nv(o, x, y):
        if o.get(x) is None or o.get(y) is None: return np.nan
        p, q = 1 / american_to_decimal(o[x]), 1 / american_to_decimal(o[y]); return p / (p + q) if 1 <= p + q <= 1.15 else np.nan
    rows = [odds.get((r.date, r.away, r.home), {}) for r in df.itertuples()]
    df["line"] = [o.get("spread_home") if o.get("spread_home") is not None else np.nan for o in rows]
    df["ps"] = [nv(o, "spread_home_odds", "spread_away_odds") for o in rows]; df["pm"] = [nv(o, "ml_home", "ml_away") for o in rows]
    for k in ("ml_home", "ml_away", "spread_home_odds", "spread_away_odds"): df[k] = [o.get(k) if o.get(k) is not None else np.nan for o in rows]
    return df


def main():
    from math import erf
    phi = np.vectorize(lambda x: .5 * (1 + erf(x / 2 ** .5)))
    for lead in (30, 360):
        df = market(build(lead)); f = (df.date < CUT).values; y = df.margin.values
        D = lambda k: (df["h_" + k] - df["a_" + k]).values
        R = np.c_[np.ones(len(df)), D("b2b"), D("t34"), D("rest")]; net = .75 * D("flat") + .25 * D("recent")
        sets = {"live": np.c_[R, net - D("pen")], "lineup": np.c_[R, D("flat"), D("recent"), D("usual"), D("lineup")]}
        k = ~np.isnan(df.line.values) & ~np.isnan(df.pm.values) & ~np.isnan(df.ps.values); L = -df.line.values
        print(f"NBAL lead {lead} market RMSE " + json.dumps({"n": [int((k & f).sum()), int((k & ~f).sum())], "fit": round(float(np.sqrt(((y - L)[k & f] ** 2).mean())), 3), "test": round(float(np.sqrt(((y - L)[k & ~f] ** 2).mean())), 3)}))
        for n, X in sets.items():
            b = np.linalg.solve(X[f].T @ X[f] + 1e-3 * np.eye(X.shape[1]), X[f].T @ y[f]); p = X @ b; sd = (y - p)[f].std()
            out = {"coef": np.round(b, 3).tolist(), "sd": round(float(sd), 2), "rmse": [round(float(np.sqrt(((y - p)[k & s] ** 2).mean())), 3) for s in (f, ~f)]}
            e, m = (y - L), (p - L); s1 = k & f
            w = float((e[s1] * m[s1]).sum() / (m[s1] ** 2).sum()); out["margin_weight"] = round(w, 3); out["margin_weight_se"] = round(float(np.sqrt((e[s1] ** 2).mean() / (m[s1] ** 2).sum())), 3)
            g = ((e - w * m) ** 2 - e ** 2)[k & ~f]; out["test_mse_gain"] = [round(float(g.mean()), 3), boot(g, df.date.values[k & ~f])]
            for mk, pr, pc, yy, keys in (("ml", phi(p / sd), df.pm.values, (y > 0) * 1., ("ml_home", "ml_away")), ("spread", phi((p - L) / sd), df.ps.values, (y > L) * 1., ("spread_home_odds", "spread_away_odds"))):
                q = k & (np.abs(y - L) > 1e-9) if mk == "spread" else k
                a_, c_ = logit(pr), logit(np.where(np.isnan(pc), .5, pc)); grid = np.round(np.arange(-.1, 1.001, .01), 2)
                w2 = float(grid[int(np.argmin([ll(expit(v * a_ + (1 - v) * c_), yy)[q & f].mean() for v in grid]))]); v = max(w2, 0); P = expit(v * a_ + (1 - v) * c_)
                r = {"w": w2, "model_ll": round(float(ll(pr, yy)[q & ~f].mean()), 5), "market_ll": round(float(ll(expit(c_), yy)[q & ~f].mean()), 5)}
                for lab, s in (("fit", q & f), ("test", q & ~f)):
                    z = (ll(P, yy) - ll(expit(c_), yy))[s]; r[lab + "_gain"] = [round(float(z.mean()), 5), boot(z, df.date.values[s])]
                    for th in (.02, .04):
                        bt = []
                        for i in np.where(s)[0]:
                            for pp, kk, win in ((P[i], keys[0], yy[i] == 1), (1 - P[i], keys[1], yy[i] == 0)):
                                o = df[kk].values[i]
                                if np.isnan(o): continue
                                dc = american_to_decimal(o)
                                if pp * dc - 1 > th: bt.append((dc - 1 if win else -1., df.date.values[i]))
                        if len(bt) > 25: r[f"{lab}_bets_{th}"] = [len(bt), round(float(np.mean([x[0] for x in bt])), 4), boot(np.array([x[0] for x in bt]), np.array([x[1] for x in bt]))]
                out[mk] = r
            # Bigger disagreements: does the final margin land on the model's side of the line?
            for t in (3, 5): 
                for lab, s in (("fit", k & f), ("test", k & ~f)):
                    z = s & (np.abs(m) >= t) & (np.abs(e) > 1e-9); out[f"side_{t}_{lab}"] = [int(z.sum()), round(float((np.sign(e) == np.sign(m))[z].mean()), 4) if z.sum() else None]
            print(f"NBAL lead {lead} {n} " + json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
