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
 assert.match(html,/too few to tell skill from luck/);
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
 assert.match(html,/Separate historical backtest/);
 assert.match(html,/61 games/);
 assert.deepEqual(errors,[]);
});

test("mixed scoring units are not presented as a single point average",()=>{
 reset();
 t.state.data.recent.push(game(3,"nhl",3,2,1,-1));
 const rows=t.rcData("all").rows;
 const w=t.rcWeightData("all",rows,"margin","recent");
 assert.equal(w.normalized,true);near(w.values[0],0);
 assert.equal(w.unit,"% vs books");
 assert.match(t.resultsDashboard("all"),/Pick one sport to see points, goals or runs/);
 assert.match(kpi(t.resultsDashboard("all"),"margin"),/NHL<small>1 game, in goals/);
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
   assert.doesNotMatch(card,/%|blend|squared|Log loss/i);
   for(const sport of ["nfl","nba"]) {
     const st=t.rcStats(rows.filter(r=>r.g.sport===sport&&r.m===m));
     assert.match(card,new RegExp(sport.toUpperCase()+"<small>"+st.n+" games?, in points</small></th><td class=\"(best)?\">"+st.model.toFixed(1)+"</td><td class=\"(best)?\">"+st.market.toFixed(1)+"</td>"));
   }
   const head=section(html,"rc-head");
   assert.doesNotMatch(head,/data-rc-combined|% vs books/);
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
     assert.ok(kpi(single,m).includes('">'+st.model.toFixed(1)+"</td>"),kpi(single,m));
     assert.doesNotMatch(kpi(single,m),/% vs books/);
     assert.match(section(single,"rc-trend"),/average miss \(points\)/);
     assert.match(section(single,"rc-weights"),/Vertical axis: points/);
     assert.doesNotMatch(section(single,"rc-head"),/data-rc-combined/);
   }
 }

 t.state.resultMarket="all";
 assert.doesNotMatch(t.renderResults(),/<th>% vs books<\/th>|15% blend/);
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
 assert.match(kpi(only,"margin"),/in points/);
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
 assert.doesNotMatch(html,/NaN|Infinity|undefined/);
 t.state.data.recent[1].markets[0].consensus.line=10;
 const empty=t.resultsDashboard("all");
 assert.doesNotMatch(empty,/NaN|Infinity|undefined/);
 assert.deepEqual(errors,[]);
});


test("Russdex Results visual charts render hero tiles, vs-books bars, trend area, sport breakdown, daily form, and plays bars", () => {
  reset();
  const a = { n: 10, days: 3, model: 8.5, books: 9.2, mix: 9.0, closer: 6, books_closer: 3, ties: 1, model_hits: 0, model_picks: 0, books_hits: 0, books_picks: 0, model_bias: 0.4, books_bias: -0.2 };
  const win = { ...a, model: 19, books: 23, mix: 22, model_hits: 7, model_picks: 10, books_hits: 6, books_picks: 10 };
  const play = { w: 14, l: 8, p: 1, void: 0, open: 2, units: 4.5, games: 6, max_per_game: 4, close_n: 18, close_positive: 12, close_sum: 0.25, moved_n: 3, moved_positive: 2 };
  const blk = (plays = {}) => ({ games: 12, paired_games: 10, finished: 10, pending: 2, overdue: 0, accuracy: { margin: a, total: a, win }, plays });
  const now = new Date().toISOString();
  t.state.resultPeriod = "week";
  t.state.resultSport = "all";
  t.state.rxTrendMetric = "win";
  t.state.rxSportMetric = "win";
  t.state.data.recent = [
    game(1, "nfl", 27, 20, 6, -3),
    game(2, "nba", 112, 104, 5, -4),
    { ...game(3, "nba", 108, 115, -4, 3), start_utc: "2026-12-26T20:00:00+00:00", snapshot_captured_at: "2026-12-26T18:00:00+00:00" },
    { ...game(4, "nhl", 4, 2, 1.2, -1.5), start_utc: "2026-12-27T20:00:00+00:00", snapshot_captured_at: "2026-12-27T18:00:00+00:00" }
  ];
  t.state.data.results_monitor = {
    version: 1,
    generated_at: now,
    sources: { projections: now, forecasts: now, props: now, price_watch: now, timing: now },
    periods: {
      today: { from: "2026-12-29", to: "2026-12-29", sports: {} },
      yesterday: { from: "2026-12-28", to: "2026-12-28", sports: {} },
      week: { from: "2026-12-23", to: "2026-12-29", sports: { nba: blk({ model_props: play, prop_price: play }), nhl: blk({ main_price: play }) } },
      month: { from: "2026-11-30", to: "2026-12-29", sports: { nba: blk({ model_props: play }) } },
      all: { from: null, to: "2026-12-29", sports: { nba: blk({ model_props: play }) }, evidence: [] }
    },
    timing: [],
    minimum_games: 200,
    minimum_days: 30
  };

  const html = t.renderResults();
  assert.match(html, /class="rx-hero-grid"/);
  assert.match(html, /class="rx-ring"/);
  assert.match(html, /class="rx-spark"/);
  assert.match(html, /class="rx-chart-box rx-vs-box"/);
  assert.match(html, /class="rx-chart-box rx-plays-box"/);
  assert.match(html, /class="rx-area-svg"/);
  assert.match(html, /Cumulative winner accuracy/);
  assert.match(html, /By sport/);
  assert.match(html, /class="rx-sp-row"/);
  assert.match(html, /Daily form/);
  assert.match(html, /class="rx-day-tile/);
  assert.match(html, /data-act="rx-tip"/);
  assert.doesNotMatch(html, /NaN|Infinity|undefined|paper|bankroll|stake/i);

  // Metric toggles work for Spread and Total
  t.state.rxTrendMetric = "margin";
  t.state.rxSportMetric = "total";
  const toggled = t.renderResults();
  assert.match(toggled, /Cumulative spread closeness/);
  assert.match(toggled, /class="rx-div-track"/);
  assert.doesNotMatch(toggled, /NaN|Infinity|undefined/i);

  // Single sport hides multi-sport breakdown and shows literal sport units
  t.state.resultSport = "nba";
  const single = t.renderResults();
  assert.doesNotMatch(single, /class="rx-sp-list"/);
  assert.match(single, /8.5 points/);
  assert.doesNotMatch(single, /NaN|Infinity|undefined/i);

  // Empty period (today) renders gracefully without broken charts or NaN
  t.state.resultSport = "all";
  t.state.resultPeriod = "today";
  const empty = t.renderResults();
  assert.match(empty, /class="rx-hero-grid"/);
  assert.match(empty, /Needs at least 2 finished games in this window to plot a trend/);
  assert.match(empty, /View 7 days/);
  assert.doesNotMatch(empty, /class="rx-vs-box"/);
  assert.doesNotMatch(empty, /class="rx-plays-box"/);
  assert.doesNotMatch(empty, /NaN|Infinity|undefined|paper|bankroll|stake/i);

  // CSS respects prefers-reduced-motion and index.html has bumped cache key
  const cssText = fs.readFileSync(path.join(__dirname, "../styles.css"), "utf8");
  const idxText = fs.readFileSync(path.join(__dirname, "../index.html"), "utf8");
  assert.match(cssText, /prefers-reduced-motion:\s*reduce[\s\S]*\.rx-bar-fill/);
  assert.match(idxText, /app\.js\?v=r1229161500/);
  assert.deepEqual(errors, []);
});

test("Russdex Results charts use shades of green for plays and results, with no coral/red on non-disagreements", () => {
  reset();
  const worseAcc = { n: 6, days: 3, model: 11.5, books: 8.5, mix: 8.8, closer: 1, books_closer: 5, ties: 0, model_hits: 0, model_picks: 0, books_hits: 0, books_picks: 0, model_bias: 0.5, books_bias: -0.1 };
  const worseWin = { ...worseAcc, model: 28, books: 18, mix: 19, model_hits: 2, model_picks: 6, books_hits: 5, books_picks: 6 };
  const negPlay = { w: 2, l: 6, p: 0, void: 0, open: 0, units: -4.2, games: 8, max_per_game: 2, close_n: 8, close_positive: 2, close_sum: -0.1, moved_n: 1, moved_positive: 0 };
  const posPlay = { w: 5, l: 2, p: 1, void: 0, open: 0, units: 2.8, games: 8, max_per_game: 2, close_n: 8, close_positive: 5, close_sum: 0.2, moved_n: 1, moved_positive: 1 };
  const blk = (plays = {}) => ({ games: 6, paired_games: 6, finished: 6, pending: 0, overdue: 0, accuracy: { margin: worseAcc, total: worseAcc, win: worseWin }, plays });
  const now = new Date().toISOString();
  t.state.resultPeriod = "week";
  t.state.resultSport = "all";
  t.state.rxTrendMetric = "win";
  t.state.rxSportMetric = "margin";
  t.state.data.recent = [
    game(1, "nfl", 10, 27, 6, -3),
    game(2, "nba", 95, 112, 5, -4),
    { ...game(3, "nba", 108, 115, 4, -3), start_utc: "2026-12-26T20:00:00+00:00", snapshot_captured_at: "2026-12-26T18:00:00+00:00" }
  ];
  t.state.data.results_monitor = {
    version: 1,
    generated_at: now,
    sources: { projections: now, forecasts: now, props: now, price_watch: now, timing: now },
    periods: {
      today: { from: "2026-12-29", to: "2026-12-29", sports: {} },
      yesterday: { from: "2026-12-28", to: "2026-12-28", sports: {} },
      week: { from: "2026-12-23", to: "2026-12-29", sports: { nba: blk({ main_price: negPlay, model_props: posPlay }), nhl: blk({}) } },
      all: { from: "2026-12-23", to: "2026-12-29", sports: {} }
    }
  };
  const html = t.renderResults();
  assert.match(html, /rx-tone-soft/);
  assert.match(html, /rx-seg-win/);
  assert.match(html, /rx-seg-loss/);
  assert.match(html, /rx-g-soft/);
  assert.match(html, /rx-seg-bk/);
  assert.match(html, /rx-div-bk/);
  assert.match(html, /rc-play-soft/);
  assert.match(html, /rc-play-strong/);
  assert.match(html, /Bright green ≥ 55%, mid green 45–54%, muted green &lt; 45%/);
  assert.doesNotMatch(html, /rx-tone-bad|rx-seg-bad|rx-div-bad|rx-dot-bad|ff8e9d|coral/i);
  const cssText = fs.readFileSync(path.join(__dirname, "../styles.css"), "utf8");
  const rxCss = cssText.slice(cssText.indexOf("/* ---------- Russdex Results visual charts ---------- */"));
  assert.doesNotMatch(rxCss, /--bad|#ff8e9d|#ff7c90|#ff9eab|rgba\(180,\s*56,\s*82/i);
  assert.deepEqual(errors, []);
});
