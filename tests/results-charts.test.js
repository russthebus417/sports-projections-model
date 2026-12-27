"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const errors = [];
const sandbox = {document:{readyState:"loading",addEventListener(){}},console:{...console,error:(...a)=>errors.push(a)},Date,Intl,Math};
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, "globalThis.test={state,rcData,rcStats,rcRelative,rcTrend,rcWeightData,rcBins,resultsDashboard,renderResults,companionClick};})();"),sandbox);
const t=sandbox.test;
const clone=x=>JSON.parse(JSON.stringify(x));

function game(id,sport,home,away,modelMargin,bookLine) {
 return {sport,event_id:String(id),away:{abbr:"AAA",name:"Away"},home:{abbr:"HHH",name:"Home"},
 start_utc:"2026-12-25T"+(id===1?"18":"21")+":00:00+00:00",snapshot_captured_at:"2026-12-25T17:00:00+00:00",
 proj:{margin_home:modelMargin,total:44,home_win_prob:.7},result:{home_score:home,away_score:away},
 markets:[
 {market:"spread",consensus:{line:bookLine}},
 {market:"total",consensus:{line:48}},
 {market:"moneyline",consensus:{fair_prob_b:.6}}
 ]};
}
function reset() {
 errors.length=0;
 t.state.resultSport="all";t.state.resultMarket="all";t.state.resultWeightMarket="win";
 t.state.resultWeightSource="recent";t.state.resultTrendMarket="margin";t.state.resultGameLimit=6;
 t.state.data={meta:{},slate:[],recent:[game(1,"nfl",27,20,6, -3),game(2,"nba",100,110, -2, 8)],
 performance:{sports:{},clv:{all:{n:0,positive:0,mean:null}}},
 forecast_tracker:{pending:{nfl:2},weight_study:{weights:[0,5,10,15,25,50,100],sports:{}}}};
}
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-8,a+" != "+b);

test("paired results use home-margin signs and identical games",()=>{
 reset();
 const d=t.rcData("all"), margin=d.rows.filter(r=>r.m==="margin");
 assert.equal(d.rows.length,6);
 assert.equal(margin[0].market,3);
 assert.equal(margin[0].actual,7);
 const s=t.rcStats(margin);
 near(s.model,4.5);near(s.market,3);
 near(margin[0].blend,.15*6+.85*3);
 const win=t.rcStats(d.rows.filter(r=>r.m==="win"));
 near(win.model,(.09+.49)/2*100);
 near(win.market,(.16+.36)/2*100);
});

test("deduplicates games and excludes postgame, missing, and tied winner data",()=>{
 reset();
 const g=t.state.data.recent[0];
 t.state.data.slate=[clone(g)];
 assert.equal(t.rcData("all").rows.length,6);
 const late=game(3,"nfl",20,10,3,-3);late.snapshot_captured_at=late.start_utc;
 const missing=game(4,"nhl",3,2,1,-1);missing.markets=[];
 const tie=game(5,"nfl",20,20,1,-1);
 t.state.data.recent.push(late,missing,tie);
 const d=t.rcData("all");
 assert.equal(d.excluded,1);
 assert.equal(d.rows.filter(r=>r.key==="nfl:3"||r.key==="nhl:4").length,0);
 assert.equal(d.rows.filter(r=>r.key==="nfl:5"&&r.m==="win").length,0);
 assert.match(t.resultsDashboard("all"),/No paired pregame comparison/);
});

test("weight curves and calibration bins derive from paired forecasts",()=>{
 reset();
 const rows=t.rcData("all").rows;
 const w=t.rcWeightData("all",rows,"margin","recent");
 assert.deepEqual(Array.from(w.weights),[0,5,10,15,25,50,100]);
 near(w.values[0],0);near(w.values[6],112.5);
 assert.equal(w.normalized,true);
 const single=t.rcWeightData("nfl",rows,"margin","recent");
 near(single.values[0],4);near(single.values[6],1);
 assert.equal(t.rcWeightData("all",rows,"margin","tracker").n,0);
 t.state.data.forecast_tracker.weight_study.sports={nfl:{margin:{n:4,errors:{0:5,5:4.8,10:4.5,15:4,25:4.2,50:4.6,100:5.2}}}};
 t.state.resultWeightSource="tracker";t.state.resultMarket="margin";
 let html=t.resultsDashboard("nfl");
 assert.match(html,/Lowest error so far: 15%/);
 assert.match(html,/rc-best-ring/);
 assert.match(html,/Based on 4 games/);
 const bins=t.rcBins(rows.filter(r=>r.m==="win"),"model");
 assert.equal(bins.reduce((n,b)=>n+b.n,0),2);
 near(bins[3].p,.7);near(bins[3].y,.5);
});

test("sport and market filters update charts, scorecards, and team links",()=>{
 reset();
 t.state.resultSport="nfl";t.state.resultMarket="total";
 let html=t.resultsDashboard("nfl");
 assert.match(html,/data-rc-kpi="total"/);
 assert.doesNotMatch(html,/data-rc-kpi="margin"|data-rc-kpi="win"/);
 assert.match(html,/--sport:#475569/);
 assert.doesNotMatch(html,/--sport:#5b6ee1/);
 assert.match(html,/data-act="team" data-k="nfl" data-id="HHH"/);
 assert.match(html,/Win probability calibration is shown/);
 t.state.resultMarket="all";
 html=t.resultsDashboard("all");
 assert.match(html,/id="rc-trend"/);assert.match(html,/id="rc-weights"/);
 assert.match(html,/Perfect calibration/);
 assert.match(html,/Early sample/);
 assert.doesNotMatch(html,/NaN|undefined|paper|bankroll|stake/i);
 assert.deepEqual(errors,[]);
});

test("empty sports and populated closing-line and historical data render honestly",()=>{
 reset();
 let html=t.resultsDashboard("mlb");
 assert.match(html,/No finished MLB games/);
 assert.match(html,/No graded win probabilities yet/);
 assert.doesNotMatch(html,/NaN|undefined/);
 t.state.data.performance.clv.all={n:10,positive:6,mean:.02,moved_n:3,moved_positive:2};
 t.state.data.historical_backtest={sports:{nfl:{n_games:61,ml_brier:.23,ml_close:.21}}};
 html=t.resultsDashboard("all");
 assert.match(html,/6 of 10 watched prices/);
 assert.match(html,/Separate historical backtest/);
 assert.match(html,/61 games/);
 t.state.resultMarket="win";
 html=t.resultsDashboard("all");
 assert.match(html,/Closing-line value is published across all markets only/);
 assert.deepEqual(errors,[]);
});

test("mixed scoring units are not presented as a single point average",()=>{
 reset();
 t.state.data.recent.push(game(3,"nhl",3,2,1,-1));
 const rows=t.rcData("all").rows;
 const w=t.rcWeightData("all",rows,"margin","recent");
 assert.equal(w.normalized,true);near(w.values[0],0);
 assert.equal(w.unit,"% vs books");
 assert.match(t.resultsDashboard("all"),/Filter to a single sport to see literal points, goals, or runs/);
});

function section(html,id) {
 const start=html.indexOf('id="'+id+'"');
 assert.ok(start>=0,id);
 return html.slice(start,html.indexOf("</section>",start));
}
function kpi(html,m) {
 const start=html.indexOf('data-rc-kpi="'+m+'"');
 assert.ok(start>=0,m);
 return html.slice(start,html.indexOf("</article>",start));
}

test("NFL and NBA combine as per-sport percentages while single sports retain points",()=>{
 reset();
 // NFL: spread model error 1, books 4 => -75%.
 // NBA: spread model error 8, books 2 => +300%.
 // Add another NBA game to verify weighting by game count.
 const third=game(3,"nba",100,110,-6,8);
 third.proj.total=54;
 t.state.data.recent.push(third);
 const rows=t.rcData("all").rows;
 const spread=rows.filter(r=>r.m==="margin"), total=rows.filter(r=>r.m==="total");
 const expectedSpread=(-75+300+100)/3;
 // NFL total: model 3, books 1 => +200%.
 // NBA totals: first model 166, books 162; third model 156, books 162.
 const nbaTotal=((166+156)/2-162)/162*100;
 const expectedTotal=(200+2*nbaTotal)/3;
 near(t.rcRelative(spread).model,expectedSpread);
 near(t.rcRelative(total).model,expectedTotal);

 for(const m of ["margin","total"]) {
   t.state.resultMarket=m;
   const html=t.resultsDashboard("all");
   const expected=(m==="margin"?expectedSpread:expectedTotal);
   const card=kpi(html,m);
   assert.ok(card.includes((expected>0?"+":"")+expected.toFixed(1)+"%"),card);
   assert.match(card,/% vs books/);
   assert.match(card,/Filter to a single sport to see literal points, goals, or runs/);
   const head=section(html,"rc-head");
   assert.match(head,new RegExp('data-rc-combined="'+m+'"'));
   const trend=section(html,"rc-trend");
   assert.match(trend,/Cumulative (spread|total) error, % vs books/);
   assert.doesNotMatch(trend,/average miss \(points\)/);
   assert.ok(trend.includes("Russdex · Dec 25 AAA at HHH: "+(expected>0?"+":"")+expected.toFixed(2)+"%"),trend);
   const weights=section(html,"rc-weights");
   assert.match(weights,/Vertical axis: % vs books/);
   const w=t.rcWeightData("all",rows,m,"recent");
   near(w.values[0],0);near(w.values[6],expected);

   for(const sport of ["nfl","nba"]) {
     const single=t.resultsDashboard(sport);
     const st=t.rcStats(rows.filter(r=>r.g.sport===sport&&r.m===m));
     assert.ok(kpi(single,m).includes(st.model.toFixed(1)+"<small>points · Russdex</small>"),kpi(single,m));
     assert.doesNotMatch(kpi(single,m),/% vs books/);
     assert.match(section(single,"rc-trend"),/average miss \(points\)/);
     assert.match(section(single,"rc-weights"),/Vertical axis: points/);
     assert.doesNotMatch(section(single,"rc-head"),/data-rc-combined/);
   }
 }

 t.state.resultMarket="all";
 assert.match(t.renderResults(),/<th>% vs books<\/th>/);
 t.state.data.forecast_tracker.weight_study.sports={
   nfl:{margin:{n:1,errors:{0:4,5:4,10:4,15:4,25:4,50:4,100:2}}},
   nba:{margin:{n:3,errors:{0:20,5:20,10:20,15:30,25:30,50:30,100:40}}}
 };
 const official=t.rcWeightData("all",rows,"margin","tracker");
 near(official.values[3],37.5);near(official.values[6],62.5);
 near(t.rcWeightData("nba",rows,"margin","tracker").values[6],40);

 // All view remains literal when only one sport has graded games.
 t.state.data.recent=t.state.data.recent.filter(g=>g.sport==="nfl");
 const only=t.resultsDashboard("all");
 assert.match(kpi(only,"margin"),/points · Russdex/);
 assert.match(section(only,"rc-trend"),/average miss \(points\)/);
 assert.doesNotMatch(section(only,"rc-head"),/data-rc-combined/);
 assert.deepEqual(errors,[]);
});

test("zero sportsbook error does not produce infinite normalized values",()=>{
 reset();
 const perfect=t.state.data.recent[0];
 perfect.markets[0].consensus.line=-7;
 const rows=t.rcData("all").rows.filter(r=>r.m==="margin");
 const rel=t.rcRelative(rows);
 assert.equal(rel.excluded,1);assert.equal(rel.n,1);near(rel.model,300);
 t.state.resultMarket="margin";
 const html=t.resultsDashboard("all");
 assert.match(html,/books' average miss for that sport was zero/);
 assert.doesNotMatch(html,/NaN|Infinity|undefined/);
 t.state.data.recent[1].markets[0].consensus.line=10;
 const empty=t.resultsDashboard("all");
 assert.match(empty,/Percentage comparison unavailable/);
 assert.doesNotMatch(empty,/NaN|Infinity|undefined/);
 assert.deepEqual(errors,[]);
});
