"use strict";
// Russdex Performance drill-downs and the Russdex logo on the bottom tab.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const root = path.join(__dirname, "..");
const source = fs.readFileSync(path.join(root, "app.js"), "utf8");
const sandbox = { document: { readyState: "loading", addEventListener() {} }, console, Date, Intl, Math };
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, "globalThis.t={state,renderResults,rxdForecastRows,rxdPlayRows,rxdSheet,companionClick};})();"), sandbox);
const t = sandbox.t;

const team = (abbr, name) => ({ abbr, name });
function dashGame(sport, id, away, home, hs, as, start) {
  return { sport, event_id: id, away: team(away, away + " Team"), home: team(home, home + " Team"), start_utc: start,
    proj: { margin_home: 1, total: 40, home_win_prob: .55 }, result: { home_score: hs, away_score: as }, markets: [] };
}
const START = "2026-12-29T20:00:00+00:00", CAP = "2026-12-29T18:00:00+00:00";
function metric(model, market, extra) { return Object.assign({ model, market, captured_at: CAP, recorded_at: CAP }, extra || {}); }

function setup() {
  const recent = [
    dashGame("nba", "1", "AAA", "BBB", 110, 100, START),   // home by 10, total 210
    dashGame("nba", "2", "CCC", "DDD", 90, 95, START),     // away by 5, total 185
    dashGame("nhl", "3", "EEE", "FFF", 3, 2, START),       // home by 1, total 5
  ];
  const acc = (n, model, books, closer, books_closer, mh, mp, bh, bp) => ({ n, model, books, closer, books_closer, ties: 0, model_hits: mh, model_picks: mp, books_hits: bh, books_picks: bp });
  t.state.data = { meta: {}, slate: [], recent, results_monitor: { version: 1, periods: {
    week: { from: "2026-12-29", to: "2026-12-29", sports: {
      nba: { paired_games: 2, accuracy: {
        win: acc(2, 20, 18, 1, 1, 2, 2, 1, 2),
        margin: acc(2, 4, 5, 1, 1, 0, 0, 0, 0),
        total: acc(2, 6, 5, 0, 2, 0, 0, 0, 0) }, plays: {} },
      nhl: { paired_games: 1, accuracy: {
        win: acc(1, 10, 12, 1, 0, 0, 1, 1, 1),
        margin: acc(1, 1, 1, 0, 0, 0, 0, 0, 0),
        total: acc(1, 1, 2, 1, 0, 0, 0, 0, 0) },
        plays: { model_props: { w: 2, l: 1, p: 0, units: 0.9, games: 1, void: 0, open: 0, close_n: 0, close_positive: 0, close_sum: 0, moved_n: 0, moved_positive: 0 } } },
    } },
  } } };
  t.state.data.results_monitor.periods.today = t.state.data.results_monitor.periods.week;
  t.state.view = "results"; t.state.resultsTab = "russdex"; t.state.resultSport = "all"; t.state.resultPeriod = "today";
  t.state.rxDrill = null;
  t.state.rxLedger = { games: {
    "nba:1": { sport: "nba", teams: ["AAA", "BBB"], start_utc: START, result: { home: 110, away: 100 }, metrics: {
      margin: metric(8, 6), total: metric(205, 200), win: metric(.7, .6) } },
    "nba:2": { sport: "nba", teams: ["CCC", "DDD"], start_utc: START, result: { home: 90, away: 95 }, metrics: {
      margin: metric(-1, -4), total: metric(190, 186), win: metric(.45, .55) } },
    "nhl:3": { sport: "nhl", teams: ["EEE", "FFF"], start_utc: START, result: { home: 3, away: 2 }, metrics: {
      margin: metric(0.5, 0.2), total: metric(5.5, 6.5), win: metric(.4, .45) } },
    // Recorded after the start: the monitor ignores it, so the drill-down must too.
    "nba:4": { sport: "nba", teams: ["GGG", "HHH"], start_utc: START, result: { home: 1, away: 0 }, metrics: {
      win: metric(.9, .9, { recorded_at: "2026-12-29T21:00:00+00:00" }) } },
  } };
  t.state.rxWatch = { bets: [], prop_bets: [], early: [], wind: [] };
  t.state.propResults = { posted: { "nhl:3": { start: START, plays: [
    { player: "Pat One", stat: "sog", side: "over", line: 2.5, price: 100, entry: CAP, status: "W", result: 4 },
    { player: "Pat Two", stat: "sog", side: "under", line: 1.5, price: -110, entry: CAP, status: "W", result: 1 },
    { player: "Pat Three", stat: "pts", side: "over", line: 0.5, price: -120, entry: CAP, status: "L", result: 0 },
  ] } }, games: {} };
}
const text = html => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

test("Performance tiles and Russdex vs books rows are buttons that open a breakdown", () => {
  setup();
  const html = t.renderResults();
  for (const k of ["winners", "spread", "total", "plays"]) assert.match(html, new RegExp('<button type="button" class="rx-hero-tile[^"]*" data-act="rx-drill" data-k="' + k + '"'));
  assert.equal((html.match(/<button type="button" class="rx-vs-row" data-act="rx-drill"/g) || []).length, 3);
  assert.equal((html.match(/class="rxd-hint/g) || []).length, 7);
  assert.doesNotMatch(html, /class="rxd-overlay"/);
  assert.doesNotMatch(text(html), /\b(paper|bankroll|stake)\b/i);
});

test("Winners breakdown explains the hit rate and lists the graded games", () => {
  setup(); t.state.rxDrill = "winners";
  const s = t.rxdSheet(), x = text(s);
  assert.match(s, /role="dialog"/);
  assert.match(x, /Winners: how we got it Today · All sports/);
  assert.match(x, /Russdex right 2 of 3/);
  assert.match(x, /Books right 2 of 3/);
  assert.match(x, /2 right ÷ 3 picks = 66\.7%/);
  assert.match(x, /Games that went into it 3/);
  assert.doesNotMatch(x, /GGG/);
  // nba:2: Russdex had home DDD at 45%, so it picked CCC; CCC won, so Russdex was right and the books (DDD 55%) were wrong.
  const at = s.indexOf('data-id="nba:2"'); assert.ok(at > 0); const row = s.slice(at);
  assert.match(row.slice(0, 1500), /CCC 55%/);
  assert.match(row.slice(0, 1500), /Russdex right/);
  assert.match(row.slice(0, 1500), /Books wrong/);
  assert.match(s, /data-act="team"/);
  assert.match(s, /data-act="rxd-game" data-id="nba:1"/);
});

test("Spread breakdown explains the percentage and shows both average misses", () => {
  setup(); t.state.rxDrill = "spread";
  const x = text(t.rxdSheet());
  // NBA: (4-5)/5 = -20%; NHL: (1-1)/1 = 0%; weighted (2*-0.2 + 1*0)/3 = -13.3%.
  assert.match(x, /Russdex vs books −13\.3%/);
  assert.match(x, /13\.3% smaller than the books/);
  assert.match(x, /NBA points 2 4\.00 5\.00/);
  assert.match(x, /NHL goals 1 1\.00 1\.00/);
  assert.match(x, /Games that went into it 3/);
  assert.match(x, /BBB by 8\.0/);
  assert.match(x, /BBB by 10\.0/);
});

test("Total breakdown lists Russdex, books and final totals", () => {
  setup(); t.state.rxDrill = "total";
  const x = text(t.rxdSheet());
  assert.match(x, /final total/);
  assert.match(x, /Russdex 205\.0 Books 200 Final 210/);
});

test("Top plays breakdown names the play type, the record and each play", () => {
  setup(); t.state.rxDrill = "plays";
  const s = t.rxdSheet(), x = text(s);
  assert.match(x, /which is Russdex player props/);
  assert.match(x, /Record 2–1/);
  assert.match(x, /\+0\.90 units ÷ 3 graded plays = \+30\.0%/);
  assert.match(x, /Plays that went into it 3/);
  assert.match(x, /Pat One Over 2\.5 shots on goal/);
  assert.match(s, /data-act="player"/);
  assert.doesNotMatch(x, /\b(paper|bankroll|stake)\b/i);
});

test("Sport filter narrows the breakdown to that sport", () => {
  setup(); t.state.resultSport = "nhl"; t.state.rxDrill = "winners";
  const x = text(t.rxdSheet());
  assert.match(x, /Today · NHL/);
  assert.match(x, /Games that went into it 1/);
  assert.match(x, /Russdex's average miss|Russdex right 0 of 1/);
});

test("Bottom Russdex tab uses the Russdex logo instead of the checkmark", () => {
  const idx = fs.readFileSync(path.join(root, "index.html"), "utf8");
  const tab = idx.slice(idx.indexOf('data-view="results"'), idx.indexOf("</button>", idx.indexOf('data-view="results"')));
  assert.match(tab, /<img class="tab-rx-mark" src="\.\/russdex-mark\.png/);
  assert.doesNotMatch(tab, /<svg/);
  assert.match(tab, /Russdex/);
  const css = fs.readFileSync(path.join(root, "styles.css"), "utf8");
  assert.match(css, /\.tab\.active \.tab-rx-mark \{ opacity: 1/);
  assert.match(css, /\.tab \.tab-rx-mark \{[^}]*opacity: \.55/);
  // The version is a month-day-time stamp, so it can't be compared by size: January sorts below December.
  const keys = [...(idx + fs.readFileSync(path.join(root, "manifest.json"), "utf8")).matchAll(/\?v=([a-z0-9-]+)/g)].map(m => m[1]);
  assert.ok(keys.length > 5); assert.match(keys[0], /^r\d{10}$/); assert.equal(new Set(keys).size, 1, "every site file carries the same version");
});
