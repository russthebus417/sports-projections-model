import json,time,statistics
from datetime import date,datetime,timedelta,timezone
import college as L, college_rosters as B
from models import college_rating as C
def main():
    now=datetime.now(timezone.utc);g=C.tidy("ncaab",C.read("ncaab",2027));today="2026-12-27";t=time.time();begin=B.current(2027);old=C.CollegeRating("ncaab",g,today,C.load_state()["ncaab"],begin);print("PROP old secs",round(time.time()-t,1))
    t=time.time();r=L.hoops_rating(2027,g,today,begin);r.version="college_hoops_v1";print("PROP new secs",round(time.time()-t,1),"level",round(r.level,2),"home",round(r.home_points,2),"last game day",g.day.max(),"sat out",sum(map(len,r.out.values())),[v for v in r.out.values()][:4])
    t=time.time();L.hoops_rating(2027,g,today,begin);print("PROP again secs",round(time.time()-t,1));top=sorted(r.m.items(),key=lambda x:-x[1])[:12];nm=dict(zip(g.h,g.hab));print("PROP top",[(nm.get(k),round(v,1)) for k,v in top])
    dm,dt,em,et,om,ot=[],[],[],[],[],[]
    for ahead in range(1,7):
        day=date(2026,12,27)+timedelta(days=ahead);games=L.scoreboard("ncaab",day);ev=L.odds("ncaab",day);print("PROP",day,"games",len(games),"with odds",len(ev))
        for x in games:
            ln,_=L.match(x,ev);c=L.build("ncaab",x,ln,None,r,None,now);p=c["proj"];q=old.predict(x["home"]["id"],x["away"]["id"],x["neutral"]);assert abs(sum(v for _,v in c["how"]["pieces"])-p["margin_home"])<.011
            dm.append(p["margin_home"]-q[0]);dt.append(p["total"]-q[1]);s,o=(c["markets"][i]["consensus"]["line"] for i in(1,2))
            if s is not None: em.append(abs(p["margin_home"]+s));om.append(abs(q[0]+s))
            if o is not None: et.append(abs(p["total"]-o));ot.append(abs(q[1]-o))
            if s is not None and len(em)<14 or c["how"]["notes"]["missing"]["home"] and len(dm)<60: print("PROP ",c["away"]["abbr"],"@",c["home"]["abbr"],p["margin_home"],"line",s,"| total",p["total"],"line",o,"| old",[round(v,1) for v in q],c["how"]["pieces"],c["how"]["notes"]["missing"])
    f=lambda v:round(statistics.mean(map(abs,v)),2) if v else None
    print("PROP avg change margin",f(dm),"total",f(dt),"mean total shift",round(statistics.mean(dt),2),"| gap to line margin new",f(em),"old",f(om),"total new",f(et),"old",f(ot),"n",len(em))
if __name__=="__main__": main()
