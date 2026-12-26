"""Page layouts of the absence trackers."""
import re, requests
UA="Mozilla/5.0 (compatible; sports-projections-model; +https://github.com/russthebus417/sports-projections-model)"
def get(u): return requests.get(u,headers={"User-Agent":UA},timeout=30).text
def clean(x):
    x=re.sub(r"<(script|style|svg).*?</\1>","",x,flags=re.S);x=re.sub(r"<img[^>]*>","<img>",x);x=re.sub(r'\s(style|class|href|target|rel|scope|colspan|data-[\w-]+|aria-[\w-]+|title|width|height|loading)="[^"]*"',"",x);return re.sub(r"\s+"," ",x)
def show(k,x,a,n):
    i=[m.start() for m in re.finditer(re.escape(a),x)];print("PROP",k,"hits",len(i))
    s=x[i[-1]:i[-1]+n] if i else ""
    for q in range(0,len(s),1100): print("PROP ",s[q:q+1100],flush=True)
x=clean(get("https://www.sportsbookreview.com/picks/college-football/opt-out-tracker-injuries-transfers-coaching-changes-bowl-games-2026-27/"));show("sbr",x,"Pinstripe Bowl: Virginia vs. Northwestern",5200);show("sbrC",x,"Cactus Bowl: Minnesota vs. UCF",3300)
x=clean(get("https://www.covers.com/ncaaf/bowl-game-opt-out-tracker"));show("cov",x,"Pinstripe Bowl: Virginia vs. Northwestern",3500)
x=clean(get("https://www.covers.com/sport/football/ncaaf/injuries"));i=x.find("Heintschel")
for q in range(max(0,i-1700),i+1700,1100): print("PROP inj",x[q:q+1100])
print("PROP dates",re.findall(r"(?:Updated|updated)[^<]{0,60}",x)[:4])
