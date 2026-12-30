import sys; sys.path[:0]=['/tmp/aud','/home/claude/sports-projections-model/model','/home/claude/sports-projections-model/model/research']
import re; from fixes import *
src=open('/tmp/w/res/model/research/opens.py').read(); exec(src.split('try:')[0]+"\nfrom fixes import parts, context, say, boot\n"+src.split('from fixes import parts, context, say, boot\n')[1])
b=pd.read_pickle('/tmp/cfp/base.pkl'); b=b[b.own&(b.season>=2023)].copy(); b['date']=b.day
o=pd.read_csv('/tmp/aud/cfb_open.csv',sep=';',header=None,names=['t','hn','an','os','ot']); o['day']=pd.to_datetime(o.t,utc=True).dt.tz_convert('America/New_York').dt.strftime('%Y-%m-%d'); k=lambda s:re.sub('[^a-z]','',str(s).lower()); o['k']=o.day+o.hn.map(k); b['k']=b.day+b.hn.map(k); j=b.merge(o.drop_duplicates('k')[['k','os','ot']],on='k',how='left'); print(b.hn.iloc[0],o.hn.iloc[0],'matched',j.os.notna().sum(),'of',len(j))
study('CFB spread',j[['date','h','a','neutral']].assign(o=j.live,y=j.ym,c=j.cm,op=-j.os),'margin',30,(.5,.8),((1,2),(2,3),(3,5),(5,30)),14,120)
study('CFB total',j[['date','h','a','neutral']].assign(o=j.live_t,y=j.yt,c=j.ct,op=j.ot),'total',30,(.5,.8),((1,3),(3,5),(5,30)),14,120)
