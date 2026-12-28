"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "..");
const appSource = fs.readFileSync(path.join(root, "app.js"), "utf8");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");

function makeEnv(storage = {}, fixedTime = null) {
  const appEl = { innerHTML: "" };
  const updatedEl = { textContent: "" };
  const document = {
    readyState: "complete",
    hidden: false,
    activeElement: null,
    querySelector: (s) => ({ "#app": appEl, "#updated": updatedEl })[s] || null,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener() {},
  };
  const sandbox = {
    document,
    window: { scrollY: 0, pageYOffset: 0, scrollTo() {}, addEventListener() {} },
    location: { origin: "https://russthebus417.github.io", pathname: "/sports-projections-model/", hash: "#slate", replace() {} },
    history: { scrollRestoration: "auto", state: null, pushState() {}, replaceState() {}, back() {} },
    localStorage: { getItem: k => k in storage ? storage[k] : null, setItem: (k, v) => { storage[k] = String(v); }, removeItem: k => { delete storage[k]; } },
    sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    console,
    setTimeout: () => 0,
    clearTimeout() {},
    setInterval: () => 0,
    clearInterval() {},
    Intl, Date, Math, JSON, Number, String, Array, Object, RegExp, Error, Promise, Map, Set,
    encodeURIComponent, decodeURIComponent, parseFloat, parseInt, isFinite, isNaN,
    fetch: async () => ({ ok: false, status: 404 }),
  };
  if (fixedTime) {
    sandbox.Date = class extends Date {
      constructor(...args) { super(...(args.length ? args : [fixedTime])); }
      static now() { return fixedTime; }
    };
  }
  sandbox.globalThis = sandbox;
  const idx = appSource.lastIndexOf("})();");
  const hook = appSource.slice(0, idx) + "globalThis.__b4 = { state, fx, fxRipple, fxPropsRipple, fxTrend, fxTrendHistory, fxTrendToday, fxCompare, fxClick, fxChange, fxRippleData, fxSplit, renderGame, renderStats, injuryBoardBlock, gameDetail }; })();";

  vm.runInNewContext(hook, sandbox);
  return sandbox.__b4;
}

const NOW = Date.parse("2026-12-28T15:00:00Z");
function fixture() {
  const e = makeEnv({}, NOW);
  const g = {
    sport: "nba", event_id: "1", start_utc: "2026-12-29T00:30:00Z", status: "STATUS_SCHEDULED",
    away: { abbr: "NO", name: "New Orleans Pelicans" }, home: { abbr: "TOR", name: "Toronto Raptors" },
    injury_report: [{ team: "TOR", player: "Star Player", status: "Out" }, { team: "TOR", player: "Other Out", status: "Out" }],
    markets: [
      { market: "spread", consensus: { line: -4.5 } },
      { market: "moneyline", consensus: { fair_prob_a: .35, fair_prob_b: .65 } }
    ]
  };
  const dates = ["2026-12-20", "2026-12-21", "2026-12-23", "2026-12-25", "2026-12-27"];
  function player(name, team, opp, mins, pts, indexes = [0,1,2,3,4]) {
    return { name, pos: "", gp: indexes.length,
      stats: { min: [mean(indexes.map(i => mins[i])), indexes.map(i => mins[i])], pts: [mean(indexes.map(i => pts[i])), indexes.map(i => pts[i])] },
      games: indexes.map(i => [dates[i], opp, team === "TOR" ? 1 : 0, team, 100, 90, "g" + i]) };
  }
  function mean(a) { return a.reduce((x,y) => x+y,0)/a.length; }
  const tor = {
    games: [
      ["2026-12-20","NO",1,100,90,-3,180,-150],
      ["2026-12-21","NO",0,90,100,3,190,130],
      ["2026-12-23","NO",1,95,95,0,200,-110],
      ["2026-12-25","NO",2,100,80,-10,180,-300],
      ["2026-12-27","NO",1,110,100,-6,205,-200]
    ],
    players: [
      player("Star Player","TOR","NO",[30,30,30,30,30],[20,20,20,20,20],[0,1,2]),
      player("Team Mate","TOR","NO",[20,20,20,30,40],[10,10,10,20,30]),
      player("Other Out","TOR","NO",[25,25,25,25,25],[10,10,10,10,10])
    ]
  };
  const no = {
    games: [
      ["2026-12-20","TOR",0,90,100,3,180,130],
      ["2026-12-21","TOR",1,100,90,-3,190,-150],
      ["2026-12-23","TOR",0,95,95,0,200,-110],
      ["2026-12-25","TOR",2,80,100,10,180,250],
      ["2026-12-27","TOR",0,100,110,6,205,170]
    ],
    players: [player("Away Player","NO","TOR",[30,30,30,30,30],[5,10,15,20,25])]
  };
  e.state.data = { meta: { date: "2026-12-28", sports: ["nba"] }, slate: [g], recent: [] };
  e.state.teams = { sports: { nba: { teams: [{abbr:"TOR",name:"Toronto Raptors"},{abbr:"NO",name:"New Orleans Pelicans"}] } } };
  e.state.teamFiles.nba = { at: NOW, data: { season: 2027, teams: { TOR: tor, NO: no } } };
  e.state.props = { generated_at: new Date(NOW).toISOString(), games: { "nba:1": { "Team Mate": { team: "TOR", stats: { pts: { line: 18.5, books: [] } } } } } };
  return { e, g, tor, no };
}
const plain = html => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

test("injury ripple uses existing dated logs before the new history is published", () => {
  const {e,g} = fixture();
  assert.doesNotMatch(e.fxRipple(g,"overview"), /Team Mate/);
  e.fx.open["ripple:overview:nba:1"] = true;
  const html = e.fxRipple(g,"overview"), text = plain(html);
  assert.match(text,/Star Player/);
  assert.match(text,/Team Mate/);
  assert.match(text,/With 3 games/);
  assert.match(text,/Without 2 games/);
  assert.match(text,/20\.0 35\.0/);
  assert.match(text,/18\.5/);
  assert.match(text,/Small sample/);
  assert.match(text,/Recent published games/);
  assert.doesNotMatch(html,/<article[^>]*>[\s\S]*Other Out/);
  assert.doesNotMatch(text,/\b(paper|bankroll|stake|model)\b|NaN|undefined/i);
  e.state.view="game"; e.state.game="nba:1";
  assert.match(e.renderGame(),/Injury ripple/);
  e.state.gameTab["nba:1"]="players";
  assert.match(e.renderGame(),/Injury ripple/);
  e.state.injuryFilter="all";
  assert.match(e.injuryBoardBlock(),/Injury ripple/);
  assert.match(e.fxPropsRipple("nba"),/Injury ripple/);
});

test("injury ripple prefers full season history and includes usage", () => {
  const {e,g}=fixture();
  e.fx.history.nba={busy:false,at:Date.now(),data:{version:1,sport:"nba",season:2027,through:"2026-12-27",stats:["min","usage","pts"],teams:{TOR:{
    games:[["2026-12-20","a"],["2026-12-21","b"],["2026-12-23","c"]],
    players:[
      {id:"1",name:"Star Player",pos:"",since:0,rows:[[0,30,25,20]]},
      {id:"2",name:"Team Mate",pos:"",since:0,rows:[[0,20,10,8],[1,30,20,12],[2,40,30,16]]}
    ]}}}};
  e.fx.open["ripple:overview:nba:1"]=true;
  const text=plain(e.fxRipple(g,"overview"));
  assert.match(text,/This season/);
  assert.match(text,/Usage share 10\.0% 25\.0%/);
  assert.match(text,/With 1 game/);
  assert.match(text,/Without 2 games/);
  e.fx.history.nba.data.season=2026;
  assert.match(plain(e.fxRipple(g,"overview")),/Recent published games/);
});

test("legacy injury comparison ignores dates before a truncated player log", () => {
  const {e,g,tor}=fixture();
  const star=tor.players[0];
  star.gp=20;
  star.games=star.games.slice(1);
  for(const k of Object.keys(star.stats)) star.stats[k][1]=star.stats[k][1].slice(1);
  const d=e.fxRippleData(g,"TOR");
  const split=e.fxSplit(d,d.players[0],d.players[1],"2026-12-28");
  assert.equal(split.with.length,2);
  assert.equal(split.without.length,2);
});

test("trend builder combines filters and counts each total once", () => {
  const {e}=fixture(), data=e.state.teamFiles.nba.data;
  const f={sport:"nba",location:"any",role:"any",rest:"any",size:"any"};
  let h=e.fxTrendHistory(data,f,"2026-12-28");
  assert.equal(h.teamGames,10);
  assert.deepEqual(Array.from(h.total),[2,1,2]);
  assert.equal(h.totalGames,5);
  h=e.fxTrendHistory(data,{...f,location:"home",role:"favorite",size:"small"},"2026-12-28");
  assert.equal(h.teamGames,2);
  assert.deepEqual(Array.from(h.spread),[2,0,0]);
  h=e.fxTrendHistory(data,{...f,location:"road",rest:"b2b"},"2026-12-28");
  assert.equal(h.teamGames,1);
  assert.deepEqual(Array.from(h.spread),[0,1,0]);
  const today=e.fxTrendToday(data,{...f,location:"home",role:"favorite",size:"medium"},"2026-12-28");
  assert.equal(today.length,1);
  assert.equal(today[0].sides[0].team.abbr,"TOR");
  assert.equal(e.fxTrendToday(data,{...f,rest:"b2b"},"2026-12-28").length,1);
  assert.equal(e.fxTrendToday(data,{...f,rest:"rested"},"2026-12-28").length,0);
  assert.equal(e.fxTrendToday(data,f,"2026-12-29").length,0);
});

test("trend builder renders small samples, missing lines and matchup links", () => {
  const {e}=fixture();
  e.fx.open["trend:stats"]=true;
  let html=e.fxTrend("stats");
  assert.match(html,/Small sample/);
  assert.match(html,/data-act="note" data-id="nba:1"/);
  for(const t of Object.values(e.state.teamFiles.nba.data.teams)) for(const r of t.games){r[5]=null;r[6]=null;}
  html=e.fxTrend("stats");
  assert.match(html,/No lines/);
  assert.doesNotMatch(plain(html),/\b(paper|bankroll|stake|model)\b|NaN|undefined/i);
  e.fx.trend.sport="nfl";
  e.fxChange({getAttribute:k=>({ "data-act":"fx-trend","data-k":"sport" })[k],value:"nfl"});
  assert.equal(e.fx.trend.sport,"nfl");
});

test("player comparison is inside the Matchup tab and switches periods and players", () => {
  const {e,g}=fixture();
  e.state.view="game";e.state.game="nba:1";
  assert.doesNotMatch(e.renderGame(),/Compare players/);
  e.state.gameTab["nba:1"]="stats";
  assert.match(e.renderGame(),/Compare players/);
  e.fx.open["compare:nba:1"]=true;
  let text=plain(e.fxCompare(g));
  assert.match(text,/Away Player/);
  assert.match(text,/Points 15\.0/);
  assert.match(text,/Low–high 5–25/);
  assert.match(text,/Average swing ±6\.0/);
  e.fx.sel["compare:nba:1:1"]="team-mate|";
  text=plain(e.fxCompare(g));
  assert.match(text,/Points 15\.0 16\.0/);
  e.fx.sel["compare:nba:1:n"]="10";
  assert.match(e.fxCompare(g),/data-k="10" aria-pressed="true"/);
  assert.equal(e.fxCompare({...g,sport:"ufc"}),"");
});

test("new sections handle missing published data", () => {
  const {e,g}=fixture();
  e.state.teamFiles={};
  e.fx.open["ripple:overview:nba:1"]=true;
  e.fx.open["compare:nba:1"]=true;
  e.fx.open["trend:stats"]=true;
  assert.match(e.fxRipple(g,"overview"),/No dated history/);
  assert.match(e.fxCompare(g),/Player history isn't available/);
  assert.match(e.fxTrend("stats"),/Past games aren't available/);
});
