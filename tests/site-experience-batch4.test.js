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
  const hook = appSource.slice(0, idx) + "globalThis.__b4 = { state, resultLogCounts, resultCountsBlock, plays, slipActionBar, handleTogglePickBtn, toggleMyPick, renderMyPicks, gradeUserPick, loadMyPicks, matchupConflicts, oddsGrid, renderProps }; })();";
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

test("Results separates official, tracked-only, void, and waiting plays without changing the log", () => {
  const e = setup();
  const list = [{ status: "W" }, { status: "L" }, { status: "P" }, { status: "W", aside: "Paused kind" }, { status: "V" }, { status: "" }];
  const before = JSON.stringify(list);
  const c = e.resultLogCounts(list);
  assert.deepEqual({ ...c }, { official: 3, aside: 1, voids: 1, other: 0, total: 5, waiting: 1 });
  const html = e.resultCountsBlock({ w: 2, l: 1, p: 1, closed: 3 }, 4, c);
  assert.match(html, /2 won, 1 lost, 1 pushed/);
  assert.match(html, /1 had none/);
  assert.match(html, /^<details class="result-counts"><summary[^>]*>Why these counts differ<\/summary>/);
  e.state.open["m:result-counts"] = true;
  assert.match(e.resultCountsBlock({ w: 2, l: 1, p: 1, closed: 3 }, 4, c), /^<details class="result-counts" open>/);
  assert.match(html, /3 official \+ 1 tracked only \+ 1 void/);
  assert.equal(JSON.stringify(list), before);
});

test("Prop plays can be saved with the displayed price and sportsbook", () => {
  const e = setup();
  setProps(e);
  const p = e.plays("nba").find(x => x.m);
  assert.ok(p);
  const html = e.slipActionBar(p);
  assert.match(html, /data-market="prop"/);
  assert.match(html, /data-player="Test Player"/);
  assert.match(html, /data-price="120"/);
  const attrs = {};
  for (const m of html.matchAll(/(data-[\w-]+)="([^"]*)"/g)) attrs[m[1]] = m[2];
  e.handleTogglePickBtn({ getAttribute: k => k in attrs ? attrs[k] : null });
  const saved = JSON.parse(e.storage.russdex_my_picks_v1)[0];
  assert.equal(saved.market, "prop");
  assert.equal(saved.price, 120);
  assert.equal(saved.book, "DraftKings");
  assert.equal(saved.line, 10.5);
});

test("Saved props grade from published results and retain their grade and closing line", () => {
  const g = game(), e = setup(g);
  setProps(e);
  e.toggleMyPick(prop());
  assert.match(e.renderMyPicks(), /Best now/);
  g.start_utc = new Date(Date.now() - 3600000).toISOString();
  g.result = { away_score: 100, home_score: 110 };
  e.state.propResults = { games: { "nba:1": { final: {}, players: {} } } };
  assert.equal(e.gradeUserPick(e.state.myPicks[0]).status, "pending");
  assert.match(e.renderMyPicks(), /Waiting for published/);

  e.state.propResults.games["nba:1"] = { final: { "Test Player": { pts: 12 }, "Bench Player": "dnp" },
    players: { "Test Player": { close: { pts: [11.5, .5] } } } };
  assert.equal(e.gradeUserPick(prop()).status, "won");
  assert.equal(e.gradeUserPick(prop({ side: "under" })).status, "lost");
  assert.equal(e.gradeUserPick(prop({ line: 12 })).status, "push");
  assert.equal(e.gradeUserPick(prop({ player: "Bench Player" })).status, "void");
  const html = e.renderMyPicks();
  assert.match(html, /Finished with 12/);
  assert.match(html, /Closing/);
  assert.match(html, /Over 11.5/);
  assert.match(html, /-115/);

  const stored = JSON.parse(e.storage.russdex_my_picks_v1);
  stored[0].startUtc = g.start_utc;
  e.storage.russdex_my_picks_v1 = JSON.stringify(stored);
  const reloaded = setup(game(), e.storage);
  reloaded.state.data.slate = [];
  reloaded.loadMyPicks();
  assert.equal(reloaded.gradeUserPick(reloaded.state.myPicks[0]).status, "won");
  assert.match(reloaded.renderMyPicks(), /Over 11.5/);
});

test("Legacy saved picks remain usable and custom picks record only an exact-line price", () => {
  const g = game();
  const legacy = { id: "nba:1|total|over|220.5", gameId: "nba:1", sport: "nba", away: "AAA", home: "BBB",
    matchup: "AAA @ BBB", startUtc: g.start_utc, market: "total", side: "over", line: 220.5, label: "Over 220.5" };
  const e = setup(g, { russdex_my_picks_v1: JSON.stringify([legacy]) });
  e.loadMyPicks();
  assert.deepEqual(JSON.parse(JSON.stringify(e.state.myPicks)), [legacy]);
  assert.match(e.renderMyPicks(), /Price wasn&#39;t recorded for this earlier pick/);

  e.toggleMyPick({ ...legacy, id: "custom", market: "spread", side: "BBB", line: -2 });
  assert.equal(e.state.myPicks[0].price, -110);
  assert.equal(e.state.myPicks[0].book, "DraftKings");
  e.toggleMyPick({ ...legacy, id: "missing", line: 219.5 });
  assert.equal(e.state.myPicks[0].price, undefined);
  assert.match(e.renderMyPicks(), /No price available at this line when saved/);

  g.start_utc = new Date(Date.now() - 3600000).toISOString();
  g.result = { away_score: 110, home_score: 115 };
  assert.equal(e.gradeUserPick(e.state.myPicks.find(p => p.id === legacy.id)).status, "won");
  e.toggleMyPick(legacy);
  assert.equal(e.state.myPicks.some(p => p.id === legacy.id), false);
});

test("Matchups explain opposing signals and ignore unrelated markets", () => {
  const g = game(), e = setup(g);
  const under = { g, kind: "gap", track: { market: "total", side: "under", line: 221.5 }, price: -115, book: "FanDuel" };
  const html = e.matchupConflicts(g, [under], []);
  assert.match(html, /Signals point in different directions/);
  assert.match(html, /Price Watch/);
  assert.match(html, /Russdex lean/);
  assert.match(html, /Russdex projects 230.0 points/);
  const over = { g, kind: "gap", track: { market: "total", side: "over", line: 220.5 }, price: -110, book: "DraftKings" };
  assert.equal(e.matchupConflicts(g, [over], []), "");
  const a = { g, kind: "nba", track: { market: "prop", side: "over", line: 10.5, player: "One", stat: "pts" } };
  const b = { g, kind: "prop_gap", track: { market: "prop", side: "under", line: 10.5, player: "Two", stat: "pts" } };
  assert.equal(e.matchupConflicts(g, [a, b], []), "");
  b.track.player = "One";
  assert.match(e.matchupConflicts(g, [a, b], []), /Signals point in different directions/);
});

test("Odds tables name the sportsbook for each best line and use three-way soccer chances", () => {
  const g = game(), e = setup(g);
  const html = e.oddsGrid(g);
  assert.match(html, /Best available line for each side/);
  assert.match(html, /odds-book">DraftKings/);
  assert.match(html, /odds-book">FanDuel/);
  assert.match(html, /odds-book">Caesars/);

  const s = game("soccer");
  s.proj = { total: 2.8, margin_home: -1, away_win_prob: .559, draw_prob: .249, home_win_prob: .192 };
  s.markets[2].consensus = { fair_prob_a: .692, fair_prob_draw: .198, fair_prob_b: .11 };
  const se = setup(s);
  const soccer = se.oddsGrid(s);
  assert.match(soccer, /AAA 56%/);
  assert.match(soccer, /AAA 69%/);
  assert.doesNotMatch(soccer, /AAA 81%|AAA 89%/);
  assert.match(soccer, /treats a draw as a separate outcome/);
});

test("Props initially shows three plays, expands on request, and links to every player", () => {
  const e = setup();
  setProps(e, 5);
  e.state.propView.sport = "nba";
  const count = h => (h.match(/data-market="prop"/g) || []).length;
  const html = e.renderProps();
  assert.equal(count(html), 3);
  assert.match(html, /Show all 5 plays/);
  assert.match(html, /data-act="props-jump"/);
  assert.match(html, /id="props-every-player"/);
  e.state.open["props-all:nba"] = true;
  const expanded = e.renderProps();
  assert.equal(count(expanded), 5);
  assert.match(expanded, /Show fewer plays/);
});

test("Scroll arrows sit beside scrolling content and assets use the new cache key", () => {
  const css = fs.readFileSync(path.join(root, "styles.css"), "utf8");
  assert.match(css, /\.scroll-wrap\.pills-wrap \{ display: flex;/);
  assert.match(css, /\.scroll-wrap\.pills-wrap > \.scroll-cue,\s*\.scroll-wrap\.table-wrap > \.scroll-cue \{ position: static;/);
  for (const file of ["index.html", "manifest.json"]) {
    const text = fs.readFileSync(path.join(root, file), "utf8");
    assert.equal(new Set([...text.matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1])).size, 1);
  }
});

test("Conflicting totals, props, and spreads distinguish shared wins from pushes", () => {
  const g = game("nhl");
  g.proj = {};
  const e = setup(g);
  function note(market, a, b, first, second) {
    const make = (side, line) => ({ market, side, line, player: "One", stat: "pts" });
    const picks = [make(first, a), make(second, b)];
    const html = e.matchupConflicts(g, [{ g, kind: "gap", track: picks[0] }], [picks[1]]);
    return (html.match(/<p>(.*?)<\/p>/) || [])[1] || "";
  }
  for (const market of ["total", "prop"]) {
    const push = note(market, 5.5, 6, "over", "under");
    assert.match(push, /If the result is 6, Over 5.5 wins and Under 6 pushes/);
    assert.doesNotMatch(push, /both win/);
    assert.match(note(market, 5.5, 6.5, "over", "under"), /If the result is 6, both win/);
    assert.match(note(market, 6, 6.5, "over", "under"), /If the result is 6, Over 6 pushes and Under 6.5 wins/);
    assert.match(note(market, 6, 6, "over", "under"), /If the result is 6, both push/);
    assert.match(note(market, 6.5, 5.5, "over", "under"), /If the result is 6, both lose/);
    const lossPush = note(market, 6.5, 6, "over", "under");
    assert.match(lossPush, /Over 6.5 loses and Under 6 pushes/);
    assert.doesNotMatch(lossPush, /both win/);
    assert.doesNotMatch(note(market, 5.25, 6.5, "over", "under"), /both win/);
  }
  // Home BBB -2.5 and away AAA +3: home by 3 pushes AAA.
  const spreadPush = note("spread", -2.5, 3, "BBB", "AAA");
  assert.match(spreadPush, /If BBB wins by 3, BBB −2.5 wins and AAA \+3 pushes/);
  assert.doesNotMatch(spreadPush, /both win/);
  assert.match(note("spread", -2.5, 3.5, "BBB", "AAA"), /If BBB wins by 3, both win/);
  assert.match(note("spread", 2.5, -2, "BBB", "AAA"), /If AAA wins by 2, BBB \+2.5 wins and AAA −2 pushes/);
  assert.match(note("spread", -3.5, 2.5, "BBB", "AAA"), /If BBB wins by 3, both lose/);
  assert.doesNotMatch(note("spread", .5, .5, "BBB", "AAA"), /both win/);
});
