"use strict";
// Today "Games" list: each upcoming card spells out Russdex vs the books per market.
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
// Fixed at noon ET so the "+3 hours" fixtures stay on today even late at night ET.
const Date = require("./fixed-clock")("2026-12-29T17:00:00Z");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const settle = () => new Promise(r => setImmediate(r));
const clone = x => JSON.parse(JSON.stringify(x));
const HOUR = 36e5;

function game(o = {}) {
  return Object.assign({
    sport: "nfl", event_id: "1", away: { abbr: "GB", name: "Packers" }, home: { abbr: "CHI", name: "Bears" },
    data_quality_badge: "good", start_utc: new Date(Date.now() + 3 * HOUR).toISOString(), start_time_et: "Today",
    proj: { away_score: 20, home_score: 24, margin_home: 4, total: 44, home_win_prob: .6 }, suspects: [],
    markets: [
      { market: "moneyline", side_labels: { a: "GB", b: "CHI" }, model: { prob_a: .4, prob_b: .6 }, consensus: { fair_prob_a: .42, fair_prob_b: .58 }, best: [] },
      { market: "spread", side_labels: { a: "GB", b: "CHI" }, model: { line: -4 }, consensus: { line: -3.5 }, best: [] },
      { market: "total", side_labels: { a: "over", b: "under" }, model: { line: 44 }, consensus: { line: 45.5 }, best: [] }
    ]
  }, o);
}
function soccer(o = {}) {
  return Object.assign({
    sport: "soccer", event_id: "7", away: { abbr: "LEE", name: "Leeds United" }, home: { abbr: "HUL", name: "Hull City" },
    data_quality_badge: "good", start_utc: new Date(Date.now() + 3 * HOUR).toISOString(), status: "Scheduled",
    proj: { away_score: 1.24, home_score: 1.18, margin_home: -0.06, total: 2.42, home_win_prob: .3359, draw_prob: .2958, away_win_prob: .3683 },
    soccer: { league_code: "EPL" },
    markets: [
      { market: "moneyline", three_way: true, model: { prob_a: .3683, prob_draw: .2958, prob_b: .3359 }, consensus: { fair_prob_a: .5283, fair_prob_draw: .2694, fair_prob_b: .2023 }, best: [] },
      { market: "total", model: { line: 2.42 }, consensus: { line: 2.5 }, best: [] }
    ]
  }, o);
}
const snap = slate => ({ meta: { schema_version: "v2.4", generated_at_et: new Date().toISOString(), date: "2026-12-25" }, slate, consolidated_discrepancies: [], upcoming: [] });

async function render(data) {
  const app = { innerHTML: "" }, events = {};
  const document = { readyState: "loading", hidden: false, activeElement: null, querySelector: s => s === "#app" ? app : null,
    querySelectorAll: () => [], getElementById: () => null, addEventListener: (k, f) => { events[k] = f; } };
  vm.runInNewContext(source, { document, window: { scrollTo() {} }, location: { hash: "" }, history: { replaceState() {} },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: async url => ({ ok: true, json: async () => url.includes("dashboard") ? clone(data) : { sports: {} } }),
    sessionStorage: { getItem: () => "[]", setItem() {} }, setInterval() {}, setTimeout, clearTimeout, console, Date, Intl });
  events.DOMContentLoaded();
  for (let i = 0; i < 6; i++) await settle();
  return app.innerHTML;
}
const card = (html, id) => { const i = html.indexOf('data-game="' + id + '"'); assert.ok(i >= 0, "card " + id); const j = html.indexOf("</article>", i); return html.slice(i, j); };
const rowOf = (c, label) => { const i = c.indexOf('<span class="gc-k">' + label + "</span>"); assert.ok(i >= 0, "row " + label); return c.slice(i, c.indexOf("</span></span>", c.indexOf("gc-f", i)) + 14); };

test("Upcoming football card labels Spread, Total and Win with Russdex and Books columns", async () => {
  const c = card(await render(snap([game()])), "nfl:1");
  assert.match(c, /class="gc" role="table" aria-label="Russdex vs the books"/);
  assert.match(c, /gc-hd"[^>]*><span class="gc-k"><\/span><span>Russdex<\/span><span>Books<\/span>/);
  assert.match(rowOf(c, "Spread"), /gc-rx"><b>CHI −4<\/b>.*gc-bk"><b>CHI −3\.5<\/b>/);
  assert.match(rowOf(c, "Total"), /gc-rx"><b>44<\/b>.*gc-bk"><b>45\.5<\/b>/);
  assert.match(rowOf(c, "Win"), /gc-rx"><b>CHI 60%<\/b>.*gc-bk"><b>CHI 58%<\/b>/);
  // Old unlabeled columns and the repeated win line are gone from upcoming cards.
  assert.doesNotMatch(c, /class="cell model-main"/);
  assert.doesNotMatch(c, /slim-win/);
  // Teams stay clickable and the watchlist star stays.
  assert.match(c, /data-act="team"[^>]*data-id="GB"/);
  assert.match(c, /class="pin gc-pin"/);
});

test("Small gaps say Agrees with books; bigger gaps show the Russdex lean, side and gap size", async () => {
  const c = card(await render(snap([game()])), "nfl:1");
  assert.match(rowOf(c, "Spread"), /gc-agree" title="Agrees with books"><i aria-hidden="true">✓<\/i> Agrees/);   // 0.5 points, under the 2.5 NFL threshold
  assert.match(rowOf(c, "Total"), /gc-agree" title="Agrees with books"><i aria-hidden="true">✓<\/i> Agrees/);    // 1.5 points
  assert.match(rowOf(c, "Win"), /gc-agree" title="Agrees with books"><i aria-hidden="true">✓<\/i> Agrees/);      // 2 pts

  const big = game({ event_id: "2", proj: { away_score: 17, home_score: 28, margin_home: 10.9, total: 54.5, home_win_prob: .75 },
    markets: [
      { market: "moneyline", model: { prob_b: .75 }, consensus: { fair_prob_b: .64 }, best: [] },
      { market: "spread", model: { line: -10.9 }, consensus: { line: -4.5 }, best: [] },
      { market: "total", model: { line: 54.5 }, consensus: { line: 60.5 }, best: [] }
    ] });
  const b = card(await render(snap([big])), "nfl:2");
  assert.match(rowOf(b, "Spread"), /gc-lean gc-t\d" title="Russdex lean[^"]*"><b><span class="gc-sr">Russdex <\/span>Lean CHI −4\.5<\/b><small>6\.4 points<\/small>/);
  assert.match(rowOf(b, "Total"), /gc-lean gc-t\d" title="Russdex lean[^"]*"><b><span class="gc-sr">Russdex <\/span>Lean Under 60\.5<\/b><small>6\.0 points<\/small>/);
  assert.match(rowOf(b, "Win"), /gc-lean gc-t\d" title="Russdex lean[^"]*"><b><span class="gc-sr">Russdex <\/span>Lean CHI to win<\/b><small>11 pts higher<\/small>/);
});

test("Opposite favorites are called a Russdex lean even when the gap is under the threshold", async () => {
  const g = game({ event_id: "3", sport: "nba", proj: { margin_home: -0.77, total: 211.7, home_win_prob: .4778 },
    markets: [
      { market: "moneyline", model: { prob_b: .4778 }, consensus: { fair_prob_b: .5184 }, best: [] },
      { market: "spread", consensus: { line: -1.5 }, best: [] },
      { market: "total", consensus: { line: 203.5 }, best: [] }
    ] });
  const c = card(await render(snap([g])), "nba:3");
  assert.match(rowOf(c, "Spread"), /gc-opposite" title="Russdex lean[^"]*"><b><span class="gc-sr">Russdex <\/span>Lean GB \+1\.5<\/b><small>2\.3 points/);
  assert.match(rowOf(c, "Win"), /gc-opposite" title="Russdex lean[^"]*"><b><span class="gc-sr">Russdex <\/span>Lean GB to win<\/b>/);
});

test("NHL puck line compares each side's chance to cover the 1.5 line", async () => {
  const g = game({ event_id: "4", sport: "nhl", away: { abbr: "CBJ", name: "Blue Jackets" }, home: { abbr: "MTL", name: "Canadiens" },
    proj: { margin_home: 0.52, total: 5.93, home_win_prob: .5876 },
    markets: [
      { market: "moneyline", model: { prob_b: .5876 }, consensus: { fair_prob_b: .5751 }, best: [] },
      { market: "spread", model: { line: -0.52, prob_a: .6232, prob_b: .3768 }, consensus: { line: -1.5, fair_prob_a: .6695, fair_prob_b: .3305 }, best: [] },
      { market: "total", consensus: { line: 5.75 }, best: [] }
    ] });
  const c = card(await render(snap([g])), "nhl:4");
  const r = rowOf(c, "Puck line");
  assert.match(r, /gc-rx"><b>MTL −1\.5<\/b><small>38% cover<\/small>/);
  assert.match(r, /gc-bk"><b>MTL −1\.5<\/b><small>33% cover<\/small>/);
  assert.match(r, /title="Agrees with books"/);
});

test("Soccer card labels the projected score, xG goals and the 3-way result vs books", async () => {
  const c = card(await render(snap([soccer()])), "soccer:7");
  assert.match(c, /<span class="gc-k">Score<\/span><span class="gc-v gc-rx gc-span"><b>LEE 1\.2 – HUL 1\.2<\/b><small>projected<\/small>/);
  assert.match(rowOf(c, "Goals"), /gc-rx"><b>2\.42 xG<\/b>.*gc-bk"><b>2\.5<\/b>.*✓<\/i> Agrees/);
  assert.match(c, /<span class="gc-oh" aria-hidden="true"><span class="gc-k">Result<\/span><span>LEE<\/span><span>Draw<\/span><span>HUL<\/span><\/span>/);
  assert.match(c, /<span class="gc-o"><span class="gc-k">Russdex<\/span><b class="gc-rx"><small>LEE<\/small>37%<\/b><b class="gc-rx"><small>Draw<\/small>30%<\/b><b class="gc-rx"><small>HUL<\/small>34%<\/b><\/span>/);
  assert.match(c, /<span class="gc-o"><span class="gc-k">Books<\/span><b class="gc-bk"><small>LEE<\/small>53%<\/b><b class="gc-bk"><small>Draw<\/small>27%<\/b><b class="gc-bk"><small>HUL<\/small>20%<\/b><\/span>/);
  assert.match(c, /<span class="gc-3f"><span class="gc-flag gc-lean gc-t5" title="Russdex lean HUL win"><b><span class="gc-sr">Russdex <\/span>Lean HUL win<\/b><small>13 pts higher<\/small>/);
  assert.doesNotMatch(c, /sc-prob-track/);
  assert.match(c, /data-act="team"[^>]*data-id="LEE"/);
  assert.match(c, /class="pin gc-pin gc-pin-sc"/);
});

test("Finished games keep their score and grading marks, with no comparison block", async () => {
  const f = game({ start_utc: new Date(Date.now() - 4 * HOUR).toISOString(), status: "Final", result: { home_score: 27, away_score: 20 } });
  const c = card(await render(snap([f])), "nfl:1");
  assert.match(c, /class="cell score/);
  assert.doesNotMatch(c, /class="gc"/);
});

test("Lean colors use the green tier palette, red only marks opposite-side picks, and the cache key is bumped", () => {
  const css = fs.readFileSync(path.join(__dirname, "../styles.css"), "utf8");
  for (let i = 1; i <= 5; i++) assert.match(css, new RegExp("\\.gc-lean\\.gc-t" + i + " \\{ background: var\\(--s" + i + "\\)"));
  assert.match(css, /\.gc-lean\.gc-opposite \{ background: transparent; color: var\(--bad\)/);
  const idx = fs.readFileSync(path.join(__dirname, "../index.html"), "utf8");
  assert.doesNotMatch(idx, /r1229165500/);
  const keys = [...idx.matchAll(/\?v=(r\d+)/g)].map(m => m[1]);
  assert.ok(keys.length >= 5 && keys.every(k => k === keys[0]));
  assert.doesNotMatch(source.slice(source.indexOf("function gamesCompare"), source.indexOf("function gamesCompare") + 200), /\b(paper|bankroll|stake)\b/i);
});
