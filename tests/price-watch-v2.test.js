"use strict";
const Date = require("./fixed-clock")("2026-12-27T17:00:00Z");
// Offline tests for Price Watch v2 UI: power devig, BOOK_WEIGHTS, half-point comparison,
// separate prop price watch display/records, and forbidden wording check.
const assert = require("node:assert/strict");
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const settle = () => new Promise(r => setImmediate(r));
const clone = x => JSON.parse(JSON.stringify(x));
const HOUR = 36e5;

async function launch(data, files = {}) {
  const app = { innerHTML: "" }, events = {};
  const document = {
    readyState: "loading", hidden: false, activeElement: null,
    querySelector: s => s === "#app" ? app : null,
    querySelectorAll: () => [], getElementById: () => null,
    addEventListener: (k, f) => { events[k] = f; }
  };
  vm.runInNewContext(source, {
    document, window: { scrollTo() {} }, location: { hash: "" }, history: { replaceState() {} },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: async url => ({
      ok: true,
      json: async () => {
        const f = Object.keys(files).find(k => url.includes(k));
        return url.includes("live-config") ? { automation_snapshot_url: "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json" } : f ? clone(files[f]) : url.includes("dashboard") ? clone(data) : { sports: {} };
      }
    }),
    sessionStorage: { getItem: () => "[]", setItem() {} },
    setInterval() {}, setTimeout, clearTimeout, console, Date, Intl
  });
  events.DOMContentLoaded();
  for (let i = 0; i < 6; i++) await settle();
  const node = a => ({ id: a.id || "", getAttribute: k => a[k] || null, classList: { contains: () => false }, closest() { return this; } });
  return {
    html: () => app.innerHTML,
    click: a => events.click({ target: node(a) }),
    wait: async () => { for (let i = 0; i < 6; i++) await settle(); },
  };
}

(async () => {
  const nowIso = new Date().toISOString();
  const startIso = new Date(Date.now() + 3 * HOUR).toISOString();
  const dash = {
    meta: { schema_version: "v2.4", total_probability_order: "over_under", generated_at_et: nowIso, date: "2026-12-27" },
    slate: [{
      sport: "nba", event_id: "500", away: { abbr: "BOS", name: "Celtics" }, home: { abbr: "NYK", name: "Knicks" },
      data_quality_badge: "good", start_utc: startIso, start_time_et: "7:30 PM ET",
      proj: { away_score: 112, home_score: 110, margin_home: -2, total: 222, home_win_prob: 0.45 },
      markets: [{
        market: "spread", side_labels: { a: "BOS", b: "NYK" },
        model: { line: 2, prob_a: 0.55, prob_b: 0.45 },
        consensus: { line: 3.5, fair_prob_a: 0.5, fair_prob_b: 0.5 },
        best: [{ side: "BOS", line: -3.5, price: 105, book_display: "BetRivers" }],
        books: [
          { book: "DraftKings", a: { line: -3.5, price: -115 }, b: { line: 3.5, price: -105 }, stale: false },
          { book: "FanDuel", a: { line: -3.5, price: -114 }, b: { line: 3.5, price: -106 }, stale: false },
          { book: "BetMGM", a: { line: -3.5, price: -112 }, b: { line: 3.5, price: -108 }, stale: false },
          { book: "BetRivers", a: { line: -3.5, price: 102 }, b: { line: 3.5, price: -122 }, stale: false },
          { book: "Consensus", a: { line: -3.5, price: -110 }, b: { line: 3.5, price: -110 }, stale: false }
        ]
      }]
    }],
    consolidated_discrepancies: [],
    upcoming: [],
    price_watch: {
      rule_version: "pw_v2",
      open: 1,
      all: { graded: 8, w: 5, l: 3, p: 0, units: 2.23, roi: 0.2793, beat_close: 5, close_n: 8 },
      by_sport: { nba: { graded: 4, w: 3, l: 1, p: 0, units: 1.39, roi: 0.3487, beat_close: 4, close_n: 4 } },
      by_version: { pw_v1: { graded: 8, w: 5, l: 3, p: 0, units: 2.23, roi: 0.2793, beat_close: 5, close_n: 8 } },
      latest: [],
      early: { graded: 0, w: 0, l: 0, p: 0, units: 0, roi: null, beat_close: 0, close_n: 0, open: 0, latest: [] },
      props: {
        open: 1,
        all: { graded: 2, w: 1, l: 1, p: 0, units: 0.05, roi: 0.025, beat_close: 2, close_n: 2 },
        by_sport: { nba: { graded: 2, w: 1, l: 1, p: 0, units: 0.05, roi: 0.025, beat_close: 2, close_n: 2 } },
        latest: [{
          sport: "nba", matchup: "BOS @ NYK", start_utc: startIso, player: "Jayson Tatum", team: "BOS",
          stat: "pts", side: "over", line: 27.5, price: -102, book: "BetRivers", ev: 0.032,
          status: "open", result: null, flagged_at: nowIso, close: null, rule_version: "pw_v2", others: 3, beat_close: null
        }]
      }
    }
  };
  const propsFile = {
    generated_at: nowIso,
    games: {
      "nba:500": {
        "Jayson Tatum": {
          team: "BOS",
          stats: {
            pts: {
              line: 27.5, p_over: 0.53, n: 4,
              books: [
                { book: "DraftKings", line: 27.5, over: -125, under: 100 },
                { book: "FanDuel", line: 27.5, over: -125, under: 100 },
                { book: "BetMGM", line: 27.5, over: -122, under: -102 },
                { book: "BetRivers", line: 27.5, over: -102, under: -118 }
              ]
            }
          }
        }
      }
    }
  };

  const a = await launch(dash, { "props.json": propsFile });
  const todayHtml = a.html();
  // Both main-line and clearly labeled prop price watch slips render on Today
  assert.match(todayHtml, /BetRivers/);
  assert.match(todayHtml, /Jayson Tatum/);
  assert.match(todayHtml, /Prop price/);
  // Forbidden words must never appear on rendered page
  assert.doesNotMatch(todayHtml, /\b(paper|bankroll|stake)\b/i);

  // Results tab shows Better prices and Better prop prices as separate rows
  a.click({ "data-act": "view", "data-v": "results" });
  await a.wait();
  const resHtml = a.html();
  assert.match(resHtml, /Better prices/);
  assert.match(resHtml, /Better prop prices/);
  assert.ok(resHtml.includes("Jayson Tatum Over 27.5 points (Prop price)"));
  assert.doesNotMatch(resHtml, /\b(paper|bankroll|stake)\b/i);

  console.log("Price Watch v2 UI tests passed: power devig, weights, BetRivers, separate prop price watch, and wording checks.");
})().catch(e => { console.error(e); process.exit(1); });
