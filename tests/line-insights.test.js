"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../app.js"),"utf8");
const sandbox={document:{readyState:"loading",addEventListener(){}},console,Date,Intl};
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, "globalThis.test = {state,liRanked,liRankSection,liWhy,liGameDetail,liLeanBox,intradayChart,movementChart,oddsGrid}; })();"),sandbox);
const t=sandbox.test;
const future=new Date(Date.now()+3*3600000).toISOString(), past=new Date(Date.now()-3600000).toISOString();
function game(id,start){return {sport:"nba",event_id:id,away:{abbr:"AAA",name:"Away"},home:{abbr:"HHH",name:"Home"},start_utc:start,status:"STATUS_SCHEDULED",
 markets:[{market:"spread",consensus:{line:-3}},{market:"total",consensus:{line:220}}],movement:{spread_open:-2,spread_now:-3,total_open:220,total_now:220},line_history:[]};}
const a=game("1",future),b=game("2",future),c=game("3",past),d=game("4",future);
d.status="STATUS_POSTPONED";
const forecast=(score,text,dir=-1,dirText="Toward HHH",tier=4,norm=2.0)=>({score,level:score>=40?"Higher":"Moderate",tier,tier_label:tier>=5?"Largest":tier===4?"Large":"Medium",norm_move:norm,est_move:2,est_move_text:"~2 pts",projected_close:{kind:"range",low:-4,high:-2,text:"HHH -4 to HHH -2"},line:-3,line_text:"HHH -3",direction:dir,direction_text:dirText,substantive:true,signals:[{kind:"momentum",points:score,text}]});
const explanation={market:"spread",from:-2,to:-3,move_text:"HHH -2 → HHH -3",moved:true,early_timing:true,summary:"Spread moved from HHH -2 to HHH -3.",reasons:[{kind:"injury",text:"AAA is missing Star Guard."}],market_notes:["DraftKings was first."],context:[]};
t.state.data={meta:{generated_at_et:new Date().toISOString()},slate:[a,b,c,d],recent:[]};
t.state.sport="all";t.state.scope="all";
t.state.lineInsights={updated_at:new Date().toISOString(),games:{
 "nba:1":{explanations:{spread:explanation},forecasts:{spread:forecast(30,"<script>alert(1)<\/script>",-1,"Toward HHH")}},
 "nba:2":{explanations:{},forecasts:{spread:forecast(50,"Books disagree.",0,"")}},
 "nba:3":{explanations:{spread:explanation},forecasts:{spread:forecast(90,"Started")}},
 "nba:4":{explanations:{},forecasts:{spread:forecast(80,"Postponed")}}
}};
assert.deepEqual(Array.from(t.liRanked(),x=>x.g.event_id),["2","1"]);
let html=t.liRankSection();
assert.match(html,/Experimental/);
assert.match(html,/Lines with biggest potential moves/);
assert.match(html,/li-move-key/);
assert.match(html,/li-item li-s4/);
assert.match(html,/Possible close \(est\.\):/);
assert.match(html,/not a proven edge or a betting recommendation/);
assert.doesNotMatch(html,/<script>/);
assert.match(html,/&lt;script&gt;/);
assert.doesNotMatch(html,/\+50|\+30|li-points/);
assert.doesNotMatch(html,/Possible direction:.*Unclear/);
assert.match(html,/li-lean-box/);
assert.match(html,/Possible lean: Toward HHH/);
assert.match(html,/Could go either way/);
t.state.liMarket="total";
assert.equal(t.liRanked().length,0);
t.state.liMarket="all";
const whyHtml=t.liWhy(a,"spread",true);
assert.match(whyHtml,/AAA is missing Star Guard/);
assert.match(whyHtml,/Some reports predate saved line history/);
const detailHtml=t.liGameDetail(a);
assert.match(detailHtml,/Spread \(HHH -2 → HHH -3\):/);
assert.equal((detailHtml.match(/AAA is missing Star Guard/g)||[]).length,1);
assert.match(t.intradayChart(a),/Why this line may have moved/);
assert.match(t.movementChart(a),/Why this line may have moved/);
assert.match(t.oddsGrid(a),/Why these lines may have moved/);
assert.equal(t.liWhy(b,"total",false),"");
// Totals use the same prominent callout; team logos load eagerly and retain an abbreviation fallback.
{
 const total=forecast(50,"Heavy Over action",1,"Toward a higher total");
 total.lean={kind:"market",side:"over",label:"Leans Over",detail:"Betting action",move_text:"up to ~1 pt",strong:false,swings:null};
 assert.match(t.liLeanBox(a,total,"total"),/li-lean-box[\s\S]*↑[\s\S]*Leans Over/);
 total.lean={kind:"conditional",side:"under",label:"Bigger Under swing",detail:"Bigger swing if HHH players sit",move_text:"up to ~1 pt",strong:false,swings:null};
 const under=t.liLeanBox(a,total,"total");
 assert.match(under,/↓[\s\S]*Bigger Under swing/);
 assert.match(under,/If HHH players sit/);
 assert.doesNotMatch(under,/Bigger swing if/);
 const nfl={...a,sport:"nfl",away:{abbr:"NE"},home:{abbr:"NYJ"}};
 const spread=forecast(50,"Heavy NE action");
 spread.lean={kind:"conditional",side:"home",label:"Bigger swing toward NYJ",detail:"If NE players sit",move_text:"up to ~2.5 pts",strong:true,swings:null};
 const logo=t.liLeanBox(nfl,spread,"spread");
 assert.match(logo,/class="team-badge"[^>]*>NYJ<\/span>/);
 assert.match(logo,/loading="eager"/);
 assert.match(logo,/data-li-logo=/);
 assert.match(logo,/combiner\/i\?img=\/i\/teamlogos\/nfl\/500\/nyj\.png/);
}
t.state.lineInsights=null;
assert.match(t.liRankSection(),/not available/);
assert.doesNotMatch(html,/\b(paper|bankroll|stake)\b/i);
console.log("Line insights tests passed: ranking, upcoming-only filtering, explanations, move ranges, no raw points, escaping, and missing data.");
