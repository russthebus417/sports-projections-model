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

function makeEnv(storage = {}) {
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
  sandbox.globalThis = sandbox;
  const idx = appSource.lastIndexOf("})();");
  const hook = appSource.slice(0, idx) + "globalThis.__b4 = { state, renderSoccerClub, teamRoster, playerLogFor, linkedPlayerText, slip, plays, postgameBlock, rememberPregame, renderSlate, renderGame, when, when0, scheduledTime, etDay, dayPicker }; })();";
  vm.runInNewContext(hook, sandbox);
  sandbox.__b4.storage = storage;
  return sandbox.__b4;
}


function game(sport = "nba") {
  return {
    sport, event_id: "1", start_utc: new Date(Date.now() + 86400000).toISOString(),
    away: { abbr: "AAA", name: "Away Team" }, home: { abbr: "BBB", name: "Home Team" },
    proj: { total: 230, margin_home: 2, home_win_prob: .55, away_win_prob: .45 },
    markets: [
      { market: "total", side_labels: { a: "over", b: "under" }, consensus: { line: 220.5 },
        books: [
          { book: "DraftKings", a: { line: 220.5, price: -110 }, b: { line: 220.5, price: -110 } },
          { book: "FanDuel", a: { line: 220.5, price: -105 }, b: { line: 221.5, price: -115 } }
        ] },
      { market: "spread", side_labels: { a: "AAA", b: "BBB" }, consensus: { line: -2 },
        books: [{ book: "DraftKings", a: { line: 2, price: -110 }, b: { line: -2, price: -110 } }] },
      { market: "moneyline", side_labels: { a: "AAA", b: "BBB" }, consensus: { fair_prob_a: .45, fair_prob_b: .55 },
        best: [{ side: "AAA", price: 120, book: "Caesars" }, { side: "BBB", price: -140, book: "FanDuel" }] }
    ]
  };
}
function setup(g = game(), storage = {}) {
  const e = makeEnv(storage);
  e.state.data = { meta: { generated_at_et: new Date().toISOString(), sports: [g.sport] }, slate: [g], recent: [] };
  return e;
}
function prop(extra = {}) {
  return Object.assign({ id: "p1", gameId: "nba:1", sport: "nba", away: "AAA", home: "BBB", matchup: "AAA @ BBB",
    startUtc: new Date(Date.now() + 86400000).toISOString(), market: "prop", side: "over", line: 10.5,
    player: "Test Player", stat: "pts", label: "Test Player — Over 10.5 points", price: -115, book: "DraftKings" }, extra);
}
function setProps(e, count = 1) {
  const players = {}, top = [];
  for (let i = 0; i < count; i++) {
    const name = i === 0 ? "Test Player" : "Player " + i;
    players[name] = { team: "AAA", stats: { pts: { line: 10.5, proj: 14, l10: [], books: [
      { book: "DraftKings", line: 10.5, over: -115, under: -105 },
      { book: "FanDuel", line: 11.5, over: -110, under: -110 }
    ] } } };
    top.push({ player: name, team: "AAA", stat: "pts", side: "over", line: 10.5, price: 120, book: "DraftKings", proj: 14, market: .4, ours: .6, gap: .2, floor: 1.01 });
  }
  e.state.props = { generated_at: new Date().toISOString(), games: { "nba:1": players }, top: { "nba:1": top } };
}


function log(name) {
  return { name, gp: 2, stats: { pts: [15, [10, 20]] }, games: [
    ["2026-12-24", "BBB", 0, "AAA", 100, 101, "a"],
    ["2026-12-26", "BBB", 0, "AAA", 120, 100, "b"]] };
}
test("Soccer clubs open on the domestic league and can switch competitions", () => {
  const g = game("soccer");
  g.away = { abbr: "ARS", name: "Arsenal", record: "11-4-1", rank: 1, gp: 16 };
  g.soccer = { league_code: "EPL", league_name: "Premier League" };
  const e = setup(g);
  e.state.teamFiles.soccer = { at: Date.now(), data: { teams: { ARS: {
    abbr: "ARS", name: "Arsenal", league_code: "UCL", league_name: "Champions League",
    record: "3-2-1", rank: 9, gp: 6, games: [["2026-12-09", "RMA", 1, 2, 4, "UCL"], ["2026-12-20", "MAN", 1, 3, 2, "EPL"]]
  } } } };
  let html = e.renderSoccerClub("ARS");
  assert.match(html, /#1 in table/);
  assert.match(html, /11-4-1/);
  assert.match(html, /data-act="soccer-club-league"[^>]*data-k="UCL"/);
  e.state.soccerClubLeague = { ARS: "UCL" };
  html = e.renderSoccerClub("ARS");
  assert.match(html, /#9 in table/);
  assert.match(html, /3-2-1/);
  e.state.soccerClubLeague = {};
  e.state.teamFiles.soccer.data.teams.ARS.competitions = {
    EPL: { league_code: "EPL", league_name: "Premier League", record: "12-4-1", rank: 1, gp: 17, games: [] },
    UCL: { league_code: "UCL", league_name: "Champions League", record: "3-2-1", rank: 9, gp: 6, games: [] }
  };
  assert.match(e.renderSoccerClub("ARS"), /12-4-1/);
});

test("Player pages merge suffix variants, use extra logs, and link known players", () => {
  const g = game(), e = setup(g);
  e.state.teamFiles.nba = { at: Date.now(), data: { teams: { AAA: {
    games: [], players: [log("Jabari Smith"), log("Test Player")], extra_players: [log("Extra Player")]
  }, BBB: { games: [], players: [] } } } };
  g.injury_report = [{ team: "AAA", player: "Jabari Smith Jr.", status: "Out" }];
  const roster = e.teamRoster("nba", "AAA");
  assert.equal(roster.filter(p => /Jabari Smith/.test(p.name)).length, 1);
  assert.equal(e.playerLogFor("nba", "AAA", "Extra Player").games.length, 2);
  const html = e.linkedPlayerText(g, "Jabari Smith Jr. and Extra Player <script>");
  assert.match(html, /data-act="player"/);
  assert.match(html, /Extra Player/);
  assert.doesNotMatch(html, /<script>/);
  assert.equal(e.linkedPlayerText(g, "Unknown Person"), "Unknown Person");
  setProps(e);
  const p = e.plays("nba").find(x => x.m);
  assert.ok(p);
  assert.match(e.slip(p, "game"), /data-act="player"[^>]*data-n="Test Player"/);
});

test("Finished games show a factual recap and preserve pregame analysis", () => {
  const g = game(), e = setup(g);
  g.start_utc = "2026-12-27T01:00:00Z";
  g.snapshot_captured_at = "2026-12-27T00:50:00Z";
  g.result = { away_score: 120, home_score: 100 };
  e.state.data.slate = [];
  e.state.data.recent = [g];
  e.state.pregameArchive = { nba: { games: { "nba:1": Object.assign({}, g, { result: null, away: "AAA", home: "BBB", drivers: ["Saved pregame driver"] }) } } };
  e.state.teamFiles.nba = { at: Date.now(), data: { teams: { AAA: { players: [log("Test Player")] }, BBB: { players: [] } } } };
  let html = e.postgameBlock(g);
  assert.match(html, /120–100/);
  assert.match(html, /20 points/);
  assert.match(html, /Saved pregame driver/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);

  e.state.pregameArchive = {};
  g.drivers = ["After the fact"];
  g.snapshot_captured_at = "2026-12-27T03:00:00Z";
  g.sport = "soccer";
  g.proj = {};
  g.markets = [];
  html = e.postgameBlock(g);
  assert.match(html, /No pregame analysis was saved/);
  assert.doesNotMatch(html, /After the fact/);
});

test("The browser keeps pregame analysis before the archive is published", () => {
  const g = game(), e = setup(g);
  g.snapshot_captured_at = new Date(Date.now() - 60000).toISOString();
  g.drivers = ["Local saved analysis"];
  e.rememberPregame(e.state.data);
  const finished = Object.assign({}, g, { drivers: undefined, result: { away_score: 90, home_score: 100 } });
  assert.match(e.postgameBlock(finished), /Local saved analysis/);
});

test("Day picker separates today from later games and opens upcoming previews", () => {
  const today = game(), e = setup(today);
  today.start_utc = new Date().toISOString();
  const future = game("ufc");
  future.event_id = "ufc1";
  future.start_utc = new Date(Date.now() + 20 * 86400000).toISOString();
  future.away = { abbr: "F1", name: "Fighter One" };
  future.home = { abbr: "F2", name: "Fighter Two" };
  e.state.data.slate = [today, future];
  e.state.sport = "all"; e.state.scope = "all"; e.state.soccerLeague = "all";
  const tomorrow = e.etDay(Date.now() + 86400000);
  e.state.data.upcoming = [{ sport: "ncaab", event_id: "c1", matchup: "JKST @ MISS", start_utc: tomorrow + "T23:00:00Z" }];
  e.state.teams = { sports: { ncaab: { teams: [
    { abbr: "JKST", name: "Jackson State Tigers", record: "2-11" },
    { abbr: "MISS", name: "Ole Miss Rebels", record: "12-1" }
  ] } } };
  let html = e.renderSlate();
  assert.match(html, /aria-label="Choose a day"/);
  assert.match(html, /data-game="nba:1"/);
  assert.doesNotMatch(html, /data-game="ufc:ufc1"/);
  assert.match(e.when(future), /[A-Z][a-z]{2} \d{1,2}/);
  assert.match(e.when0(future), /ET$/);

  e.state.slateDay = tomorrow;
  html = e.renderSlate();
  assert.match(html, /Jackson State Tigers/);
  assert.match(html, /data-act="note" data-id="ncaab:c1"/);
  e.state.view = "game"; e.state.game = "ncaab:c1";
  html = e.renderGame();
  assert.match(html, /Early preview/);
  assert.match(html, /published a forecast for this game yet/);

  e.state.collegeAhead = { games: [{ sport: "ncaab", event_id: "c1", start_utc: tomorrow + "T23:00:00Z",
    away: { abbr: "JKST" }, home: { abbr: "MISS" }, proj: { total: 145.8 },
    markets: [{ market: "total", consensus: { line: 142.5 } }] }] };
  html = e.renderGame();
  assert.match(html, /145\.8/);
  assert.match(html, /142\.5/);
  // A forecast for a coming day opens the full game page, and never becomes one of today's games or plays.
  const full = Object.assign(game("nfl"), { event_id: "n9", start_utc: tomorrow + "T23:00:00Z", snapshot_captured_at: new Date().toISOString(), ahead: true, data_quality_badge: "good" });
  e.state.ahead = { games: [full] };
  e.state.game = "nfl:n9";
  html = e.renderGame();
  assert.doesNotMatch(html, /published a forecast for this game yet/);
  assert.match(html, /Early forecast, made/);
  assert.match(html, /data-act="game-tab"/);
  assert.equal(e.plays("all").filter((p) => p.g.event_id === "n9").length, 0);
  e.state.view = "slate";
  assert.match(e.renderSlate(), /data-game="nfl:n9"/);
  e.state.slateDay = "";
  assert.doesNotMatch(e.renderSlate(), /data-game="nfl:n9"/);
  e.state.slateDay = tomorrow;
  e.state.sport = "ufc";
  e.state.slateDay = e.etDay(future.start_utc);
  assert.match(e.renderSlate(), /data-game="ufc:ufc1"/);
});

test("Schedule-only times are read as Eastern time across New Year and daylight saving", () => {
  const e = setup();
  e.state.data.meta.generated_at_et = "2026-12-27T12:00:00-05:00";
  assert.equal(e.scheduledTime({ start_time_et: "Sat Jan 16 08:00 PM ET" }), "2027-01-17T01:00:00.000Z");
  assert.equal(e.scheduledTime({ start_time_et: "Mon Dec 28 02:00 PM ET" }), "2026-12-28T19:00:00.000Z");
  e.state.data.meta.generated_at_et = "2027-06-01T12:00:00-04:00";
  assert.equal(e.scheduledTime({ start_time_et: "Tue Jun 01 07:00 PM ET" }), "2027-06-01T23:00:00.000Z");
  assert.equal(e.scheduledTime({ start_time_et: "TBA" }), "");
});

test("All files share one cache key", () => {
  const seen = new Set([...(indexHtml + manifestJson).matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1])); assert.equal(seen.size, 1, [...seen].join(", "));
});
