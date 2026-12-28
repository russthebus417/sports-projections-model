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
  const hook = appSource.slice(0, idx) + "globalThis.__b4 = { state, marginTrendChart, scoringTrendChart, collegeChartKey, renderTeamPlus, renderUfcFighter, renderSoccerClub, teamRoster, playerLogFor, linkedPlayerText, slip, plays, postgameBlock, rememberPregame, renderSlate, renderGame, when, when0, scheduledTime, etDay, dayPicker, profileFile, profileFiles, loadProfileExtras, openHash, matchup }; })();";
  vm.runInNewContext(hook, sandbox);
  sandbox.__b4.storage = storage;
  return sandbox.__b4;
}


function setup(sport, abbr, page, summary) {
  const e = makeEnv();
  e.state.data = { meta: { date: "2026-12-27", sports: [sport] }, slate: [], recent: [] };
  e.state.view = "team";
  e.state.team = { sport, abbr };
  e.state.teams = { sports: { [sport]: { teams: [Object.assign({ abbr, name: abbr }, summary || {})] } } };
  e.state.teamFiles[sport] = { at: Date.now(), data: { season: sport === "ncaab" ? 2027 : 2026, teams: { [abbr]: page } } };
  return e;
}
function publish(e, sport, abbr, data) {
  e.profileFiles[e.profileFile(sport, abbr)] = { at: Date.now(), busy: false, data: { sport, teams: { [abbr]: data } } };
}
const collegeGames = [
  ["2026-11-05", "Coastal", 1, 113, 52],
  ["2026-11-10", "Michigan St", 0, 73, 79],
  ["2026-11-13", "Washington St", 1, 78, 99],
  ["2026-11-17", "Illinois", 0, 78, 74],
  ["2026-11-21", "Florida", 1, 80, 70],
  ["2026-11-25", "UConn", 0, 77, 63],
  ["2026-12-01", "Harvard", 1, 78, 46],
  ["2026-12-04", "Georgia", 1, 74, 63],
  ["2026-12-08", "Campbell", 1, 80, 69],
  ["2026-12-15", "Grambling", 1, 99, 64],
  ["2026-12-17", "Texas Tech", 0, 68, 48],
  ["2026-12-21", "North Carolina", 1, 70, 60]
];

test("college charts use numbered games and a full opponent key", () => {
  for (const sport of ["ncaab", "ncaaf"]) {
    const e = setup(sport, "DUKE", { games: collegeGames, players: [] }, { record: "10-2" });
    for (const chart of [e.marginTrendChart(sport, collegeGames), e.scoringTrendChart(sport, collegeGames)]) {
      const labels = [...chart.matchAll(/<text class="op"[^>]*>(.*?)<\/text>/g)].map(m => m[1]);
      assert.deepEqual(labels, Array.from({ length: 12 }, (_, i) => String(i + 1)));
    }
    const html = e.renderTeamPlus();
    assert.match(html, /@ Michigan St/);
    assert.match(html, /North Carolina/);
    assert.equal((html.match(/class="college-chart-key"/g) || []).length, 1);
  }
  const e = setup("nba", "ATL", { games: collegeGames });
  assert.match(e.marginTrendChart("nba", [["2026-12-01", "BOS", 1, 100, 90], ["2026-12-02", "NYK", 0, 90, 100]]), />BOS<\/text>/);
});

test("MLB team streak follows the displayed games, including the postseason", () => {
  const games = [
    ["2026-09-25", "SF", 0, 2, 0],
    ["2026-09-26", "SF", 0, 4, 3],
    ["2026-09-27", "SF", 0, 5, 1],
    ["2026-10-11", "MIL", 0, 1, 2],
    ["2026-10-12", "MIL", 0, 4, 7]
  ];
  const me = { name: "Los Angeles Dodgers", record: "3-0", played: 3, streak: "W3", last10: "3-0", scored: 3, allowed: 2 };
  const e = setup("mlb", "LAD", { games, players: [] }, me);
  const html = e.renderTeamPlus();
  assert.match(html, /L2 streak/);
  assert.match(html, /lost 2 straight/);
  assert.doesNotMatch(html, /W3 streak/);
  assert.match(html, /Record is regular season/);
  assert.equal(e.state.teams.sports.mlb.teams[0].streak, "W3");

  e.state.teamFiles.mlb.data.teams.LAD.games = [];
  assert.match(e.renderTeamPlus(), /W3 streak/);

  e.state.teamFiles.mlb.data.teams.LAD.games = games.slice(0, 2);
  assert.match(e.renderTeamPlus(), /W3 streak/, "keep standings when the game log is behind");
});

test("published key players render for college, soccer and MLB, with old pages as fallback", () => {
  for (const sport of ["ncaab", "ncaaf", "soccer", "mlb"]) {
    const page = { games: [], players: [], team_id: "10", league_code: "EPL", name: "Team" };
    const e = setup(sport, "ABC", page, { record: "1-0" });
    const render = () => sport === "soccer" ? e.renderSoccerClub("ABC") : e.renderTeamPlus();
    const before = render();
    assert.doesNotMatch(before, /profile-players/);
    if (sport !== "soccer") assert.match(before, /No player stats or availability notes/);

    const players = Array.from({ length: 7 }, (_, i) => ({ id: String(i + 1), name: i === 0 ? "<Player>" : "Player " + i, pos: "G", photo: i === 0 ? 1 : 0, stats: "10 pts" }));
    publish(e, sport, "ABC", { id: "10", season: sport === "ncaab" ? 2027 : 2026, ranked: true, players, competition: sport === "soccer" ? "Premier League" : undefined });
    const html = render();
    assert.match(html, /<h2>Key players<\/h2>/);
    assert.match(html, /&lt;Player&gt;/);
    assert.match(html, /headshots\/[^"]+\/players\/full\/1\.png/);
    assert.match(html, /Show 2 more players/);
    assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);

    if (sport === "soccer") {
      publish(e, sport, "ABC", { id: "99", players });
      assert.doesNotMatch(render(), /profile-players/);
    }
  }
});

test("UFC fighter pages show dated fight history and open from direct links", () => {
  const e = setup("ufc", "RODRIGUEZ", { name: "Yair Rodriguez", athlete_id: "3155420", games: [] });
  assert.doesNotMatch(e.renderUfcFighter("RODRIGUEZ"), /Fight history/);
  publish(e, "ufc", "RODRIGUEZ", { id: "3155420", fights: [
    { id: "1", date: "2024-02-24", opponent: "Brian Ortega", opponent_id: "2", result: "L", method: "Submission", round: 3 },
    { id: "2", date: "2025-04-12", opponent: "Patricio Pitbull", opponent_id: "3", result: "W", method: "Decision - Unanimous", round: 3 }
  ] });
  const html = e.renderUfcFighter("RODRIGUEZ");
  assert.match(html, /Fight history/);
  assert.match(html, /Apr 12, 2025/);
  assert.ok(html.indexOf("Patricio Pitbull") < html.indexOf("Brian Ortega"));
  assert.match(html, /Decision - Unanimous/);

  e.state.view = "slate"; e.state.team = null;
  e.openHash("team/ufc/RODRIGUEZ");
  assert.equal(e.state.view, "team");
  assert.equal(e.state.team.abbr, "RODRIGUEZ");
  e.openHash("team/ufc/D.RODRIGUE");
  assert.equal(e.state.team.abbr, "D.RODRIGUE");

  publish(e, "ufc", "RODRIGUEZ", { id: "999", fights: [{ date: "2025-01-01", opponent: "Wrong", result: "W" }] });
  assert.doesNotMatch(e.renderUfcFighter("RODRIGUEZ"), /Wrong/);
});

test("missing profile files fail quietly and are not requested repeatedly", async () => {
  const e = setup("ncaab", "DUKE", { games: collegeGames, players: [] });
  e.state.automationUrl = "https://example.invalid/dashboard.json";
  e.loadProfileExtras();
  await new Promise(resolve => setImmediate(resolve));
  const f = e.profileFiles[e.profileFile("ncaab", "DUKE")];
  assert.equal(f.busy, false);
  assert.equal(f.data, null);
  assert.match(e.renderTeamPlus(), /Duke|DUKE/);
});

test("January 16 UFC fights are reachable in the day picker with the full date", () => {
  const fight = {
    sport: "ufc", event_id: "401936040", start_utc: "2027-01-16T22:00:00+00:00", status: "STATUS_SCHEDULED",
    away: { abbr: "RODRIGUEZ", name: "Yair Rodriguez" }, home: { abbr: "GARCIA", name: "Steve Garcia" },
    proj: {}, markets: [], ufc: { event_name: "UFC Fight Night: Rodriguez vs. Garcia" }
  };
  const e = makeEnv({}, Date.parse("2026-12-27T17:00:00Z"));
  e.state.data = { meta: { date: "2026-12-27", generated_at_et: "2026-12-27T12:00:00-05:00", sports: ["ufc"] }, slate: [fight], recent: [] };
  e.state.view = "slate";
  e.state.sport = "ufc";
  e.state.scope = "all";
  const picker = e.dayPicker();
  assert.match(picker, /data-k="2027-01-16"/);
  assert.match(picker, /Jan 16, 2027/);
  e.state.slateDay = "2027-01-16";
  const html = e.renderSlate();
  assert.match(html, /Saturday, Jan 16, 2027/);
  assert.match(html, /Rodriguez/);
});

test("All files share one cache key", () => {
  const seen = new Set([...(indexHtml + manifestJson).matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1])); assert.equal(seen.size, 1, [...seen].join(", "));
});
