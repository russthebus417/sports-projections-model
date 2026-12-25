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

async function launch(p) {
  const app = {innerHTML: ""}, events = {};
  const document = {readyState: "loading", hidden: false, activeElement: null, querySelector: s => s === "#app" ? app : null, querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; }};
  vm.runInNewContext(source, {document, window: {scrollTo() {}}, location: {hash: ""}, history: {replaceState() {}}, localStorage: {getItem: () => null, setItem() {}},
    fetch: async url => url.includes("props.json") ? (p ? {ok: true, json: async () => p} : {ok: false, status: 404}) : {ok: true, json: async () => url.includes("live-config") ? {automation_snapshot_url: URL_} : JSON.parse(JSON.stringify(dash))},
    sessionStorage: {getItem: () => "[]", setItem() {}}, setInterval() {}, setTimeout, clearTimeout, console, Date, Intl});
  events.DOMContentLoaded(); for (let i = 0; i < 6; i++) await settle();
  return {html: () => app.innerHTML, click: a => events.click({target: {getAttribute: k => a[k] || null, classList: {contains: () => false}, closest() { return this; }}})};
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
  console.log("Player props tests passed: started games, best price, stats, escaping, old prices, missing file.");
})().catch(e => { console.error(e); process.exit(1); });
