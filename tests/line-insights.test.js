"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../app.js"),"utf8");
const sandbox={document:{readyState:"loading",addEventListener(){}},console,Date,Intl};
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, "globalThis.test = {state,liRanked,liRankSection,liWhy,liGameDetail,intradayChart,movementChart,oddsGrid}; })();"),sandbox);
const t=sandbox.test;
const future=new Date(Date.now()+3*3600000).toISOString(), past=new Date(Date.now()-3600000).toISOString();
function game(id,start){return {sport:"nba",event_id:id,away:{abbr:"AAA",name:"Away"},home:{abbr:"HHH",name:"Home"},start_utc:start,status:"STATUS_SCHEDULED",
 markets:[{market:"spread",consensus:{line:-3}},{market:"total",consensus:{line:220}}],movement:{spread_open:-2,spread_now:-3,total_open:220,total_now:220},line_history:[]};}
const a=game("1",future),b=game("2",future),c=game("3",past),d=game("4",future);
d.status="STATUS_POSTPONED";
const forecast=(score,text)=>({score,level:"Moderate",line:-3,line_text:"HHH -3",direction:-1,direction_text:"Toward HHH",substantive:true,signals:[{kind:"momentum",points:score,text}]});
const explanation={market:"spread",from:-2,to:-3,moved:true,summary:"Spread moved from HHH -2 to HHH -3.",reasons:[],market_notes:["DraftKings was first."],context:[]};
t.state.data={meta:{generated_at_et:new Date().toISOString()},slate:[a,b,c,d],recent:[]};
t.state.sport="all";t.state.scope="all";
t.state.lineInsights={updated_at:new Date().toISOString(),games:{
 "nba:1":{explanations:{spread:explanation},forecasts:{spread:forecast(30,"<script>alert(1)<\/script>")}},
 "nba:2":{explanations:{},forecasts:{spread:forecast(50,"Books disagree.")}},
 "nba:3":{explanations:{spread:explanation},forecasts:{spread:forecast(90,"Started")}},
 "nba:4":{explanations:{},forecasts:{spread:forecast(80,"Postponed")}}
}};
assert.deepEqual(Array.from(t.liRanked(),x=>x.g.event_id),["2","1"]);
let html=t.liRankSection();
assert.match(html,/Experimental/);
assert.match(html,/not a proven edge or a betting recommendation/);
assert.doesNotMatch(html,/<script>/);
assert.match(html,/&lt;script&gt;/);
t.state.liMarket="total";
assert.equal(t.liRanked().length,0);
t.state.liMarket="all";
assert.match(t.liWhy(a,"spread",true),/No clear reason was found/);
assert.match(t.intradayChart(a),/Why this line may have moved/);
assert.match(t.movementChart(a),/Why this line may have moved/);
assert.match(t.oddsGrid(a),/Why these lines may have moved/);
assert.equal(t.liWhy(b,"total",false),"");
t.state.lineInsights=null;
assert.match(t.liRankSection(),/not available/);
assert.doesNotMatch(html,/\b(paper|bankroll|stake)\b/i);
console.log("Line insights tests passed: ranking, upcoming-only filtering, explanations, escaping, and missing data.");
