from data import advanced
import config
d=advanced.nba_team_totals("2026-27");print("PROP nba",len(d),list(d.columns));print("PROP row",{k:(round(float(v),3) if isinstance(v,(int,float)) else str(v)) for k,v in list(d.iloc[0].to_dict().items())})
import inspect;print("PROP src",[n for n in dir(advanced) if "money" in n])
t=advanced.moneypuck_teams(2026) if hasattr(advanced,"moneypuck_teams") else None
if t is not None: print("PROP nhl",list(t.columns))
