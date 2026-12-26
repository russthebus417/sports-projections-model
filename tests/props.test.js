"use strict";
// Offline tests for the player props panel. No dependencies.
const assert = require("node:assert/strict");
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const settle = () => new Promise(r => setImmediate(r));
const URL_ = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json";
const at = h => new Date(Date.now() + h * 36e5).toISOString();
const game = (id, h) => ({sport: "nba", event_id: id, away: {abbr: "DEN", name: "Denver Nuggets"}, home: {abbr: "GS", name: "Golden State Warriors"}, data_quality_badge: "good", start_utc: at(h), proj: {}, markets: [], suspects: []});
const dash = {meta: {schema_version: "v2.4", total_probability_order: "over_under", generated_at_et: at(0)}, slate: [game("1", 3), game("2", -1)], consolidated_discrepancies: [], upcoming: []};
const books = [{book: "DraftKings", line: 27.5, over: -110, under: -110}, {book: "FanDuel", line: 27.5, over: 102, under: -125}, {book: "BetMGM", line: 26.5, over: -150, under: 120}, {book: "Caesars", line: 28.5, over: 110, under: -118}];
const player = (line, extra = {}) => ({team: "DEN", minutes: 35, sit: 0, stats: {pts: Object.assign({line, p_over: .49, n: 2, books, proj: 26.9, avg: 28.1}, extra)}});
const props = (age = 0) => {
  const many = {"Star <b>One</b>": player(27.5)};
  many["Star <b>One</b>"].stats.reb = {line: 11.5, p_over: .5, n: 1, books: [{book: "Caesars", line: 11.5, over: -115, under: -105}]};
  for (let i = 0; i < 9; i++) many["Bench " + i] = player(10.5, {books: [{book: "DraftKings", line: 10.5, over: -110, under: -110}]});
  many["Bench 8"].sit = .5;
  return {generated_at: at(-age), games: {"nba:1": many, "nba:2": many}, missing: []};
};

async function launch(p, storage = {}, results = null, hash = "") {
  const app = {innerHTML: ""}, events = {};
  const document = {readyState: "loading", hidden: false, activeElement: null, querySelector: s => s === "#app" ? app : null, querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; }};
  vm.runInNewContext(source, {document, window: {scrollTo() {}}, location: {hash}, history: {replaceState() {}}, localStorage: {getItem: k => storage[k] || null, setItem: (k, v) => { storage[k] = v; }},
    fetch: async url => url.includes("prop_results.json") ? (results ? {ok: true, json: async () => results} : {ok: false, status: 404}) : url.includes("props.json") ? (p ? {ok: true, json: async () => p} : {ok: false, status: 404}) : {ok: true, json: async () => url.includes("live-config") ? {automation_snapshot_url: URL_} : JSON.parse(JSON.stringify(dash))},
    sessionStorage: {getItem: () => "[]", setItem() {}}, setInterval() {}, setTimeout, clearTimeout, console, Date, Intl});
  events.DOMContentLoaded(); for (let i = 0; i < 6; i++) await settle();
  return {html: () => app.innerHTML, bets: () => JSON.parse(storage.spm_bets_v1 || "[]"), pick: (k, v) => events.change({target: {value: v, getAttribute: a => ({"data-act": "form-pick", "data-k": k})[a] || null, classList: {contains: () => false}, closest() { return this; }}}), click: a => events.click({target: {getAttribute: k => a[k] || null, classList: {contains: () => false}, closest() { return this; }}})};
}

(async () => {
  let a = await launch(props()), id = "nba:1";
  assert.equal(a.html().split('data-act="props"').length - 1, 1, "only the game that has not started offers props");
  assert.ok(!a.html().includes('class="prop"'));
  a.click({"data-act": "props", "data-id": id});
  let h = a.html();
  assert.equal(h.split('<details class="prop"').length - 1, 8);
  assert.ok(h.includes("Star &lt;b&gt;One") && !h.includes("<b>One</b>"), "names are escaped");
  assert.ok(h.includes("Over 27.5 <b>+102</b> <small>FanDuel") && h.includes("Under 28.5 <b>-118</b> <small>Caesars"), "a better line wins only at a fair price");
  assert.ok(h.includes("We project 26.9") && h.includes("last 10 games 28.1") && h.includes("didn't beat these lines"));
  a.click({"data-act": "props-all", "data-id": id});
  assert.equal(a.html().split('<details class="prop"').length - 1, 10); assert.ok(a.html().includes("may sit out"));
  a.click({"data-act": "prop-stat", "data-id": id, "data-k": "reb"});
  assert.equal(a.html().split('<details class="prop"').length - 1, 1); assert.ok(a.html().includes("Caesars"));
  a.click({"data-act": "props", "data-id": id}); assert.ok(!a.html().includes('class="prop"'));
  a = await launch(props(3)); a.click({"data-act": "props", "data-id": id}); assert.ok(a.html().includes("over 3 hours old"));
  a = await launch(null); assert.ok(a.html().includes("Nuggets") && !a.html().includes("Player props</button>"), "missing props leave the page intact");

  // Logging from a player row fills in the best number, price and book.
  const star = "Star <b>One</b>";
  a = await launch(props()); a.click({"data-act": "log-prop", "data-id": id, "data-k": "pts", "data-player": star, "data-side": "under"});
  assert.ok(a.html().includes("Player prop") && !a.html().includes("<b>One</b>"));
  a.click({"data-act": "form-save"});
  let b = a.bets()[0];
  assert.deepEqual([b.market, b.player, b.stat, b.side, b.line, b.price, b.book, b.kind, b.status], ["prop", star, "pts", "under", 28.5, -118, "Caesars", "paper", "open"]);
  assert.ok(a.html().includes("under 28.5 points") && a.html().includes("Against the current line"));
  // Switching player keeps a stat that player has; leaving props returns to a normal bet.
  a.click({"data-act": "form-open", "data-id": id}); a.pick("market", "prop"); a.pick("player", star); a.pick("stat", "reb"); a.pick("player", "Bench 1");
  a.click({"data-act": "form-save"}); b = a.bets()[0]; assert.deepEqual([b.player, b.stat, b.side, b.line], ["Bench 1", "pts", "over", 10.5]);
  a.click({"data-act": "form-open", "data-id": id}); a.pick("market", "prop"); a.pick("market", "spread"); assert.ok(!a.html().includes('id="f-player"'));
  // A game whose props are gone falls back instead of failing.
  a = await launch(null); a.click({"data-act": "log-prop", "data-id": id, "data-k": "pts", "data-player": star, "data-side": "over"}); assert.ok(a.html().includes("Log a bet"));

  // Grading: win, loss, push, sat out, not found, set by hand, and a game not finished yet.
  const bet = (i, o) => Object.assign({id: "b" + i, key: "nba:2", sport: "nba", matchup: "DEN @ GS", start: at(-3), market: "prop", player: star, stat: "pts", side: "over", line: 26.5, price: 100, book: "X", stake: 10, kind: "paper", at: at(-5), status: "open", close: null}, o);
  const list = [bet(1, {}), bet(2, {side: "under"}), bet(3, {line: 27}), bet(4, {player: "Sat"}), bet(5, {player: "Gone"}), bet(6, {manual: true, status: "L"}), bet(7, {key: "nba:3"}), bet(8, {player: "constructor"})];
  const res = {games: {"nba:2": {start: at(-3), players: {[star]: {team: "DEN", close: {pts: [27.5, .52]}}}, final: {[star]: {pts: 27, reb: 9}, Sat: "dnp"}}, "nba:3": {start: at(-1), players: {}, final: null}}};
  a = await launch(props(), {spm_bets_v1: JSON.stringify(list)}, res, "#bets");
  assert.deepEqual(a.bets().map(x => x.status), ["W", "L", "P", "V", "open", "L", "open", "open"]);
  assert.deepEqual(a.bets()[0].close, {line: 27.5, p: .52}); assert.equal(a.bets()[1].close.p, .48); assert.equal(a.bets()[0].score, "27 points");
  assert.ok(a.html().includes("1 better") && a.html().includes("isn't in the final box score") && a.html().includes("didn't play"));
  // Finished games list what each player did against our number and the line.
  const slate2 = dash.slate; dash.slate = [game("1", 3), Object.assign(game("2", -3), {result: {home_score: 100, away_score: 110}})];
  res.games["nba:2"].players[star].proj = {pts: 25.4}; res.games["nba:2"].players.Sat = {close: {pts: [9.5, .5]}};
  a = await launch(props(), {}, res); a.click({"data-act": "props", "data-id": "nba:2"});
  assert.ok(a.html().includes("Player results") && a.html().includes("<td>25.4</td><td>27.5</td><td>27 Under</td>") && a.html().includes("Didn't play")); dash.slate = slate2;
  // No results file: nothing is graded and the page still works.
  a = await launch(props(), {spm_bets_v1: JSON.stringify(list.slice(0, 1))}, null, "#bets");
  assert.equal(a.bets()[0].status, "open"); assert.ok(a.html().includes("Awaiting result"));
  console.log("Player props tests passed: started games, best price, stats, escaping, old prices, missing file, logging, grading.");
})().catch(e => { console.error(e); process.exit(1); });
