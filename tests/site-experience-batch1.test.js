"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");

function makeEnv(initialHash = "#slate") {
  const listeners = {};
  const winListeners = {};
  const scrolls = [];
  const historyStack = [{ state: null, hash: initialHash }];
  let histIdx = 0;

  const location = {
    get hash() { return historyStack[histIdx].hash; },
    set hash(v) { historyStack[histIdx].hash = v; },
    pathname: "/sports-projections-model/",
    replace() {},
  };

  const history = {
    scrollRestoration: "auto",
    get state() { return historyStack[histIdx].state; },
    pushState(st, _t, url) {
      historyStack.splice(histIdx + 1);
      historyStack.push({ state: st, hash: String(url || "") });
      histIdx = historyStack.length - 1;
    },
    replaceState(st, _t, url) {
      historyStack[histIdx] = { state: st, hash: url != null ? String(url) : historyStack[histIdx].hash };
    },
    back() {
      if (histIdx > 0) {
        histIdx -= 1;
        if (winListeners.popstate) winListeners.popstate({ state: historyStack[histIdx].state });
      }
    },
  };

  const app = { innerHTML: "" };
  const updated = { textContent: "" };
  const document = {
    readyState: "complete",
    hidden: false,
    activeElement: null,
    querySelector: (s) => ({ "#app": app, "#updated": updated })[s] || null,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener: (k, f) => { listeners[k] = f; },
  };

  let curScrollY = 0;
  const window = {
    get scrollY() { return curScrollY; },
    set scrollY(v) { curScrollY = v; },
    get pageYOffset() { return curScrollY; },
    scrollTo(_x, y) { curScrollY = y; scrolls.push(y); },
    addEventListener: (k, f) => { winListeners[k] = f; },
  };

  const sandbox = {
    document,
    window,
    location,
    history,
    localStorage: { getItem: () => null, setItem() {} },
    sessionStorage: { getItem: () => null, setItem() {} },
    fetch: async () => ({ ok: false, status: 404, json: async () => ({}) }),
    setInterval() {},
    setTimeout,
    clearTimeout,
    console,
    Date,
    Intl,
    URL,
  };

  const hooked = source.replace(
    /\}\)\(\);\s*$/,
    "globalThis.test = { state, oddsGrid, shopTable, projTotalFmt, isAltBookLine, scoreHero, propsBlock, renderProps, renderStats, pills, goGame, goBack, openHash, viewHash, setView, PROP_HEAD }; })();"
  );
  vm.runInNewContext(hooked, sandbox);
  return { t: sandbox.test, window, location, history, scrolls, listeners, winListeners, app };
}

test("Item 1: Matchup Overview odds table keeps main lines for both teams and Odds tab labels alternates", () => {
  const { t } = makeEnv();
  const g = {
    sport: "nba",
    event_id: "401910197",
    start_utc: new Date(Date.now() + 3600e3).toISOString(),
    away: { abbr: "CHA", name: "Charlotte Hornets" },
    home: { abbr: "MIA", name: "Miami Heat" },
    proj: { margin_home: 8.5, total: 220.4, home_win_prob: 0.72 },
    movement: {},
    markets: [
      {
        market: "spread",
        side_labels: { a: "CHA", b: "MIA" },
        consensus: { line: -9.5, fair_prob_a: 0.5, fair_prob_b: 0.5 },
        best: [
          { side: "CHA", book: "DraftKings", line: 9.5, price: -110 },
          { side: "MIA", book: "FanDuel", line: 0.5, price: -425 },
        ],
        books: [
          { book: "DraftKings", a: { line: 9.5, price: -110 }, b: { line: -9.5, price: -110 } },
          { book: "BetMGM", a: { line: 9.5, price: -108 }, b: { line: -9.5, price: -112 } },
          { book: "FanDuel", a: { line: -0.5, price: 320 }, b: { line: 0.5, price: -425 } },
        ],
      },
      {
        market: "total",
        side_labels: { a: "over", b: "under" },
        consensus: { line: 219.5, fair_prob_a: 0.5, fair_prob_b: 0.5 },
        best: [
          { side: "over", book: "DraftKings", line: 219.5, price: -110 },
          { side: "under", book: "FanDuel", line: 225.5, price: -380 },
        ],
        books: [
          { book: "DraftKings", a: { line: 219.5, price: -110 }, b: { line: 219.5, price: -110 } },
          { book: "FanDuel", a: { line: 225.5, price: 290 }, b: { line: 225.5, price: -380 } },
        ],
      },
      {
        market: "moneyline",
        side_labels: { a: "CHA", b: "MIA" },
        consensus: { fair_prob_a: 0.25, fair_prob_b: 0.75 },
        best: [
          { side: "CHA", book: "DraftKings", price: 310 },
          { side: "MIA", book: "BetMGM", price: -380 },
        ],
        books: [
          { book: "DraftKings", a: { price: 310 }, b: { price: -400 } },
          { book: "BetMGM", a: { price: 300 }, b: { price: -380 } },
        ],
      },
    ],
  };

  t.state.data = { meta: { total_probability_order: "over_under" }, slate: [g] };
  const grid = t.oddsGrid(g);
  // Overview shows main lines for both teams, never the +0.5/-425 or 225.5/-380 alternate
  assert.match(grid, /\+9\.5<\/b><small>-108</);
  assert.match(grid, /−9\.5<\/b><small>-110</);
  assert.doesNotMatch(grid, /\+0\.5<\/b><small>-425/);
  assert.match(grid, /O 219\.5<\/b><small>-110</);
  assert.match(grid, /U 219\.5<\/b><small>-110</);
  assert.doesNotMatch(grid, /225\.5/);

  // Odds tab keeps the alternate line and labels it as Alternate, without marking it best
  const shop = t.shopTable(g.markets[0], g);
  assert.match(shop, /FanDuel <span class="alt-tag">Alternate<\/span>/);
  assert.match(shop, /class="alt-row"/);
  assert.doesNotMatch(shop, /class="best">\+0\.5 -425/);
});

test("Item 2: Soccer, NHL, and MLB Russdex totals keep one decimal in oddsGrid", () => {
  const { t } = makeEnv();
  t.state.data = { meta: { total_probability_order: "over_under" }, slate: [] };
  const makeGame = (sport, total) => ({
    sport,
    event_id: sport + "-1",
    start_utc: new Date(Date.now() + 3600e3).toISOString(),
    away: { abbr: "AWY", name: "Away" },
    home: { abbr: "HOM", name: "Home" },
    proj: { margin_home: 0.4, total, home_win_prob: 0.55 },
    movement: {},
    markets: [],
  });
  assert.match(t.oddsGrid(makeGame("soccer", 3.21)), /<tr class="ours"><th scope="row">Russdex<\/th><td>.*?<\/td><td>3\.2<\/td>/);
  assert.match(t.oddsGrid(makeGame("nhl", 6.24)), /<tr class="ours"><th scope="row">Russdex<\/th><td>.*?<\/td><td>6\.2<\/td>/);
  assert.match(t.oddsGrid(makeGame("mlb", 8.21)), /<tr class="ours"><th scope="row">Russdex<\/th><td>.*?<\/td><td>8\.2<\/td>/);
  // Points sports (NBA/NFL) still use half-point formatting
  assert.match(t.oddsGrid(makeGame("nba", 220.4)), /<tr class="ours"><th scope="row">Russdex<\/th><td>.*?<\/td><td>220\.5<\/td>/);
});

test("Item 3: Game URLs preserve open tabs and phone Back restores scroll position", () => {
  const { t, window, location, history, listeners } = makeEnv("#slate");
  t.state.data = { meta: { total_probability_order: "over_under" }, slate: [], recent: [], upcoming: [] };
  // Scroll down on Today page, then open a game
  window.scrollY = 640;
  t.goGame("nba:401910197");
  assert.equal(t.state.view, "game");
  assert.equal(location.hash, "#game/nba%3A401910197");

  // Switch to Odds tab via click handler -> updates URL with replaceState
  listeners.click({
    target: {
      getAttribute: (k) => ({ "data-act": "game-tab", "data-id": "nba:401910197", "data-k": "books" })[k] || null,
      classList: { contains: () => false },
      closest() { return this; },
    },
  });
  assert.equal(t.state.gameTab["nba:401910197"], "books");
  assert.equal(location.hash, "#game/nba%3A401910197/books");

  // Refreshing with that URL restores both the game and the Odds tab
  t.state.view = "slate";
  t.state.game = null;
  t.state.gameTab = {};
  t.openHash("game/nba%3A401910197/books");
  assert.equal(t.state.view, "game");
  assert.equal(t.state.game, "nba:401910197");
  assert.equal(t.state.gameTab["nba:401910197"], "books");

  // Pressing phone Back closes the game and restores scroll position 640
  history.back();
  assert.equal(t.state.view, "slate");
  assert.equal(window.scrollY, 640);
});

test("Item 4: Sport filter pills and Stats soccer club table include scroll cues and key club columns first", () => {
  const { t } = makeEnv();
  const pillHtml = t.pills([["All", 'data-act="game-filter" data-sport="all"', true]]);
  assert.match(pillHtml, /scroll-wrap pills-wrap/);
  assert.match(pillHtml, /scroll-cue right/);

  t.state.teamSport = "soccer";
  t.state.soccerStatsLeague = "all";
  t.state.teams = {
    sports: {
      soccer: {
        teams: [
          { abbr: "ARS", name: "Arsenal", league_code: "EPL", record: "12-3-2", pts: 39, ppg: 2.29, gf: 38, ga: 14, gd: 24 },
        ],
      },
    },
  };
  const statsHtml = t.renderStats();
  assert.match(statsHtml, /scroll-wrap table-wrap/);
  assert.match(statsHtml, /table class="data teams soccer-clubs"/);
  assert.ok(statsHtml.includes('<th scope="col">Club</th><th scope="col">Pts</th><th scope="col">W-D-L</th><th scope="col">GD</th><th scope="col">PPG</th>'));
  assert.match(statsHtml, /Swipe table for more stats/);
});

test("Item 5: Players tab and Props rename Us to Russdex and clarify Over (L10)", () => {
  const { t } = makeEnv();
  assert.match(t.PROP_HEAD, />Russdex</);
  assert.doesNotMatch(t.PROP_HEAD, />Us</);
  assert.match(t.PROP_HEAD, /Over \(L10\)/);

  const g = {
    sport: "nba",
    event_id: "1",
    start_utc: new Date(Date.now() + 3600e3).toISOString(),
    away: { abbr: "CHA", name: "Hornets" },
    home: { abbr: "MIA", name: "Heat" },
    proj: {},
    markets: [],
  };
  t.state.data = { meta: {}, slate: [g] };
  t.state.props = {
    generated_at: new Date().toISOString(),
    games: {
      "nba:1": {
        "LaMelo Ball": {
          team: "CHA",
          stats: { pts: { line: 24.5, proj: 26.1, p_over: 0.55, n: 3, l10: [20, 26, 28, 30, 22, 25, 29, 18, 27, 31], books: [{ book: "FanDuel", line: 24.5, over: -110, under: -110 }] } },
        },
      },
    },
  };
  const pb = t.propsBlock(g);
  assert.match(pb, />Russdex</);
  assert.match(pb, /Over \(L10\) counts how many of the last 10 logged games went over today's line/);
  const rp = t.renderProps();
  assert.match(rp, />Russdex</);
  assert.match(rp, /Over \(L10\) counts how many of the last 10 logged games went over today's line/);
});

test("Item 6: scoreHero includes mobile separator while keeping wide class", () => {
  const { t } = makeEnv();
  const g = {
    sport: "nba",
    event_id: "1",
    away: { abbr: "CHA", name: "Hornets" },
    home: { abbr: "MIA", name: "Heat" },
    proj: { margin_home: 9.5, total: 219.5, away_score: 105.0, home_score: 114.5 },
    markets: [],
  };
  const html = t.scoreHero(g, true);
  assert.match(html, /hero-score wide/);
  assert.match(html, /<span class="hs-separator" aria-hidden="true">–<\/span>/);
});
