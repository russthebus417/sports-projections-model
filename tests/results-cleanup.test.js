"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const root = path.join(__dirname, "..");
const source = fs.readFileSync(path.join(root, "app.js"), "utf8");
const errors = [];
const sandbox = {document:{readyState:"loading",addEventListener(){}},console:{...console,error:(...a)=>errors.push(a)},Date,Intl,Math};
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, "globalThis.test={state,renderResults,rcData,rcRelative,rcStats,rcSigned};})();"), sandbox);
const t = sandbox.test;

function game(id, sport) {
  return {sport,event_id:String(id),away:{abbr:"AAA",name:"Away"},home:{abbr:"HHH",name:"Home"},
    start_utc:"2026-12-25T"+(id===1?"18":"21")+":00:00+00:00",snapshot_captured_at:"2026-12-25T17:00:00+00:00",
    proj:{margin_home:id===1?6:-2,total:44,home_win_prob:.7},
    result:sport==="nhl"?{home_score:3,away_score:2}:{home_score:27,away_score:20},
    markets:[{market:"spread",consensus:{line:-3}},{market:"total",consensus:{line:48}},{market:"moneyline",consensus:{fair_prob_b:.6}}]};
}
function reset() {
  errors.length=0;
  Object.assign(t.state,{resultSport:"all",resultMarket:"all",resultTrendMarket:"margin",resultsTab:"russdex",resultGameLimit:6,open:{},myPicks:[]});
  t.state.data={meta:{},slate:[],recent:[game(1,"nfl"),game(2,"nhl")],performance:{sports:{},clv:{}},
    price_watch:{kinds:{"nba:pts":{status:"learning",n:60,days:3,avg:.012,need:[100,7]}}}};
  t.state.propResults={games:{},posted_record:{
    nba:{w:6,l:3,p:1,units:1.8,beat:5,closed:9},
    nhl:{w:1,l:2,p:0,units:-1.1,beat:1,closed:3}}};
}
function parts() {
  const html=t.renderResults();
  const i=html.indexOf('<section class="results-details"');
  assert.ok(i>0);
  return {html,front:html.slice(0,i),details:html.slice(i)};
}
function accuracy(html) {
  const i=html.indexOf('id="results-accuracy"');
  assert.ok(i>=0);
  return html.slice(i,html.indexOf("</section>",i));
}

test("Results opens with the record, closing value, accuracy, and main chart",()=>{
  reset();
  const {html,front,details}=parts();
  assert.match(front,/Official record/);
  assert.match(front,/7-5-1/);
  assert.match(front,/\+5\.8%<\/b> return/);
  assert.match(front,/Closing-line value/);
  assert.match(front,/\+1\.2%/);
  assert.match(front,/Ahead of the close/);
  assert.match(front,/id="rc-trend"/);
  assert.match(front,/data-act="results-tab" data-k="picks"/);
  for(const sport of ["all","nfl","ncaaf","nba","ncaab","nhl","mlb","ufc","soccer"])
    assert.ok(front.includes('data-act="result-sport" data-k="'+sport+'"'),sport);
  for(const id of ["play-breakdown","accuracy-details","charts","past-games","tests","results-history"]) {
    assert.ok(!front.includes('data-id="'+id+'"'),id);
    assert.ok(details.includes('<details class="more fold"><summary data-act="more" data-id="'+id+'">'),id);
  }
  for(const text of ["By kind of play","Official plays: wins and losses","Why these counts differ","Our numbers against the sportsbooks",
    "Head-to-head by sport and market","Closing-line breakdown","Picking every game","Game by game",
    "How close our projections are","When this was updated","How Russdex did on past seasons"]) {
    assert.ok(!front.includes(text),text+" should be in details");
    assert.ok(html.includes(text),text+" should be retained");
  }
  assert.doesNotMatch(html,/couldn't load|undefined|NaN|paper|bankroll|stake/i);
  assert.deepEqual(errors,[]);
});

test("Results summary uses normalized errors for All and literal units for one sport",()=>{
  reset();
  const all=accuracy(parts().front);
  for(const m of ["margin","total"]) {
    const rel=t.rcRelative(t.rcData("all").rows.filter(r=>r.m===m));
    assert.ok(all.includes(t.rcSigned(rel.model)),all);
  }
  assert.doesNotMatch(all,/points|goals|runs/);
  for(const [sport,unit] of [["nfl","points"],["nhl","goals"]]) {
    t.state.resultSport=sport;
    const one=accuracy(parts().front);
    const stats=t.rcStats(t.rcData(sport).rows.filter(r=>r.m==="margin"));
    assert.ok(one.includes("Misses are in "+unit),one);
    assert.ok(one.includes(">"+stats.model.toFixed(1)+"</td>"),one);
    assert.doesNotMatch(one,/vs books/);
  }
  t.state.resultSport="all";
  t.state.resultMarket="total";
  const filtered=parts().front;
  assert.match(accuracy(filtered),/data-results-market="total"/);
  assert.doesNotMatch(accuracy(filtered),/data-results-market="margin"|data-results-market="win"/);
  assert.match(filtered,/Show all markets/);
});

test("Results reports negative closing value and preserves open details and My Picks",()=>{
  reset();
  t.state.resultSport="nhl";
  t.state.data.price_watch.kinds={"nhl:sog":{status:"learning",n:20,days:3,avg:-.02,need:[100,7]}};
  let html=t.renderResults();
  assert.match(html,/-2\.0%/);
  assert.match(html,/Behind the close/);
  t.state.open["m:play-breakdown"]=true;
  html=t.renderResults();
  assert.match(html,/<details class="more fold" open><summary data-act="more" data-id="play-breakdown">/);
  t.state.resultSport="ncaab";
  html=t.renderResults();
  assert.match(html,/No college basketball plays yet/);
  assert.doesNotMatch(html,/id="results-overview"/);
  t.state.resultsTab="picks";
  html=t.renderResults();
  assert.match(html,/No saved picks yet/);
  assert.match(html,/data-act="results-tab" data-k="russdex"/);
  assert.deepEqual(errors,[]);
});

test("Results assets use the updated cache key",()=>{
  for(const file of ["index.html","manifest.json"]) {
    const text=fs.readFileSync(path.join(root,file),"utf8");
    const keys=[...text.matchAll(/\?v=([^"']+)/g)].map(m=>m[1]);
    assert.ok(keys.length>0);
    assert.ok(keys.every(k=>k==="results-1"),file);
  }
});
