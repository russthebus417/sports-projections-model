"use strict";
// Offline DOM/fetch smoke tests; run with Node.js (no dependencies).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const base = {
  meta: {schema_version:"v2.4", dashboard_revision:"v2.5-wave2", generated_at_et:"2026-12-25T09:45:00-05:00", date:"2026-12-25"},
  slate: [], consolidated_discrepancies: [], upcoming: []
};
function game(sport, id, a, b) {
  return {
    sport, event_id:id, away:{abbr:a,name:"Away"}, home:{abbr:b,name:"Home"},
    data_quality_badge:"degraded", start_utc:"2099-12-25T20:00:00Z",
    proj:{away_score:22, home_score:27, home_win_prob:.67, margin_home:5, total:49.39},
    markets:[
      {market:"moneyline", side_labels:{a,b}, model:{prob_a:.33,prob_b:.67}, consensus:{fair_prob_a:.4,fair_prob_b:.6}, best:[{side:a,price:140,book:"Example"}, {side:b,price:-150,book:"Example"}]},
      {market:"spread", side_labels:{a,b}, model:{line:-5,prob_a:.44,prob_b:.56}, consensus:{line:-3.75,fair_prob_a:.48,fair_prob_b:.52}},
      {market:"total", side_labels:{a:"over",b:"under"}, model:{line:49.39,prob_a:.4481,prob_b:.5519}, consensus:{line:47.75,fair_prob_a:.48,fair_prob_b:.52}, market_informed:{line:47.75,prob_a:.2,prob_b:.8}}
    ]
  };
}
base.slate = [game("nfl","123","GB","CHI"),game("nba","123","PHI","LAL")];
base.consolidated_discrepancies = [{sport:"nfl",event_id:"123",market:"total",side:"over",line:48.5,price:-110,book:"Example",tier:"watch",p_indep:.53,p_informed:.54,ev:.03,stake_fraction:0}];
const clone = obj => JSON.parse(JSON.stringify(obj));
const settle = () => new Promise(resolve => setImmediate(resolve));
async function launch(data, storage = {}) {
  const app = {innerHTML:""}, updated = {}, refresh = {}, notice = {};
  const events = {};
  let fail = false, auditFail = false, snapshot = clone(data);
  const document = {
    readyState:"loading", hidden:false, activeElement:null,
    querySelector(s) { return ({"#app":app,"#updated":updated,"#refreshBtn":refresh,"#snapshotNotice":notice})[s] || null; },
    querySelectorAll() { return []; }, addEventListener(k, fn) { events[k] = fn; },
    getElementById() { return null; }
  };
  const context = {document, window:{scrollTo(){}}, location:{hash:""}, history:{replaceState(){}}, localStorage:{getItem:k=>storage[k]||null,setItem:(k,v)=>storage[k]=v},
    fetch: async url => ({ok: !(url.includes("dashboard") ? fail : auditFail),status:503,json:async()=>url.includes("dashboard")?clone(snapshot):{sports:{}} }),
    setInterval(){}, console, Date, Intl};
  vm.runInNewContext(source, context);
  events.DOMContentLoaded(); await settle();
  function action(attributes, isTab = false) {
    const node = {id:attributes.id||"",getAttribute(k){return attributes[k]||null;}, classList:{contains:x=>isTab&&x==="tab"},closest(){return this;}};
    events.click({target:node});
  }
  return {app, updated, refresh, notice, storage, action, events, fail(){fail=true;}, succeed(){fail=false;}, auditFail(){auditFail=true;}, setData(d){snapshot=clone(d);}, async reload(){action({id:"refreshBtn"});await settle();}};
}
(async () => {
  const a = await launch(base);
  assert.match(a.app.innerHTML,/data-act="slate-day" data-k="2099-12-25"/);
  a.action({"data-act":"slate-day","data-k":"2099-12-25"});
  assert.match(a.app.innerHTML,/>Games</);
  assert.match(a.app.innerHTML,/<span class="gc-k">Spread<\/span><span class="gc-v gc-rx"><b>CHI −5<\/b><\/span><span class="gc-v gc-bk"><b>CHI −4<\/b>/); assert.match(a.app.innerHTML,/<span class="gc-k">Total<\/span><span class="gc-v gc-rx"><b>49\.5<\/b><\/span><span class="gc-v gc-bk"><b>47\.75<\/b>/);
  assert.doesNotMatch(a.app.innerHTML,/Range of results/);
  a.action({"data-act":"toggle","data-id":"nfl:123"});
  a.action({"data-act":"game-tab","data-id":"nfl:123","data-k":"stats"});
  assert.match(a.app.innerHTML,/data-k="stats" aria-pressed="true">Matchup/);
  a.action({"data-act":"game-tab","data-id":"nfl:123","data-k":"books"});
  assert.doesNotMatch(a.app.innerHTML,/Over 47\.75<\/td>/);      // one market at a time
  const spreadTab=a.app.innerHTML; a.action({"data-act":"line-kind","data-id":"nfl:123","data-k":"total"});
  assert.match(a.app.innerHTML,/Over 47\.75<\/td><td>55%/);
  assert.match(spreadTab,/CHI −3\.75<\/td><td>56%/);
  assert.match(spreadTab,/GB \+3\.75<\/td><td>44%/);
  a.action({"data-act":"game-filter","data-sport":"nfl","data-scope":"all"});
  assert.match(a.app.innerHTML,/data-game="nfl:123"/);
  assert.doesNotMatch(a.app.innerHTML,/data-game="nba:123"/);
  a.action({"data-act":"save","data-id":"nfl:123"});
  a.action({"data-act":"scope","data-scope":"saved"});
  assert.match(a.app.innerHTML,/aria-label="Unsave GB at CHI"/);
  assert.equal(a.storage.spm_saved_games_v1,'["nfl:123"]');
  const b = await launch(base,a.storage);
b.action({"data-act":"slate-day","data-k":"2099-12-25"});
  b.action({"data-act":"toggle","data-id":"nfl:123"});
  assert.match(b.app.innerHTML,/aria-label="Unsave GB at CHI"/);
  b.action({"data-act":"scope","data-scope":"saved"});
  assert.doesNotMatch(b.app.innerHTML,/data-game="nba:123"/);
  a.fail();await a.reload();
  assert.match(a.app.innerHTML,/Refresh failed/);
  assert.match(a.app.innerHTML,/data-game="nfl:123"/);
  a.succeed();await a.reload();
  assert.doesNotMatch(a.app.innerHTML,/Refresh failed/);
  for(const view of ["props","results","stats","calc","audit","slate"]){
    a.action({"data-view":view},true);
    assert.ok(a.app.innerHTML.length>100,view);
    assert.doesNotMatch(a.app.innerHTML,/Could not load projections/);
  }
  const correct = clone(base);
  correct.meta.total_probability_order = "over_under";
  correct.slate[0].markets[2].model.prob_a=.5519;
  correct.slate[0].markets[2].model.prob_b=.4481;
  const c = await launch(correct);
c.action({"data-act":"slate-day","data-k":"2099-12-25"});
  c.action({"data-act":"toggle","data-id":"nfl:123"});c.action({"data-act":"game-tab","data-id":"nfl:123","data-k":"books"});c.action({"data-act":"line-kind","data-id":"nfl:123","data-k":"total"});
  assert.match(c.app.innerHTML,/Over 47\.75<\/td><td>55%/);
  const unknown = clone(base);unknown.meta.dashboard_revision="future";
  const d = await launch(unknown);
d.action({"data-act":"slate-day","data-k":"2099-12-25"});
  d.action({"data-act":"toggle","data-id":"nfl:123"});d.action({"data-act":"game-tab","data-id":"nfl:123","data-k":"books"});d.action({"data-act":"line-kind","data-id":"nfl:123","data-k":"total"});
  assert.match(d.app.innerHTML,/Side order unverified/);
  assert.doesNotMatch(d.app.innerHTML,/Over 47/);
  a.setData({});await a.reload();
  assert.match(a.app.innerHTML,/Refresh failed/);
  assert.match(a.app.innerHTML,/Invalid dashboard snapshot/);
  // Actual current data should also render when provided.
  const fixture = path.join(__dirname,"../data/dashboard.json");
  if (fs.existsSync(fixture)) {
    const real = await launch(JSON.parse(fs.readFileSync(fixture,"utf8")));
    assert.match(real.app.innerHTML,/data-game=/);
    for (const g of JSON.parse(fs.readFileSync(fixture,"utf8")).slate) { real.action({"data-act":"toggle","data-id":g.sport+":"+g.event_id}); real.action({"data-act":"game-tab","data-id":g.sport+":"+g.event_id,"data-k":"stats"}); }
    assert.match(real.app.innerHTML,/Range of results/);
  }
  console.log("Companion smoke tests passed: totals, precise lines, market-informed quote, sport-safe filters/saves, cached refresh failure, tabs, unknown schema and current data.");
})().catch(e=>{console.error(e);process.exitCode=1;});
