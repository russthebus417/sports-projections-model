"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
// The sample games have real dates, so the clock stands still before they start.
const Date = require("./fixed-clock")("2026-12-28T17:00:00Z");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "../app.js"), "utf8");
const errors = [];
const sandbox = {
  document: { readyState: "loading", addEventListener() {} },
  console: { ...console, error: (...a) => errors.push(a) },
  Date, Intl, Math,
};
vm.runInNewContext(
  source.replace(
    /\}\)\(\)\;\s*$/,
    "globalThis.test={state,SPORTS,sportStyle,sportTag,unitOf,matchupName,board,ufcBoardRow,analyzer,gameDetail,ufcTaleOfTape,ufcWhatIf,renderUfcFighter,renderStats,rcData,rcStats,gradeGame};})();"
  ),
  sandbox
);
const t = sandbox.test;

function sampleUfcBout(completed = false) {
  return {
    sport: "ufc",
    event_id: completed ? "401913649" : "401932014",
    start_utc: completed ? "2026-12-13T02:00:00+00:00" : "2027-01-17T02:00:00+00:00",
    snapshot_captured_at: completed ? "2026-12-12T20:00:00+00:00" : "2026-12-26T18:00:00+00:00",
    status: completed ? "STATUS_FINAL" : "STATUS_SCHEDULED",
    total_probability_order: "over_under",
    away: {
      abbr: "GARCIA", name: "Steve Garcia", record: "19-5-0",
      headshot: "https://a.espncdn.com/i/headshots/mma/players/full/3023804.png",
      nickname: "Mean Machine", age: 34, height: "6' 0\"", reach: "75\"", stance: "Southpaw",
      stats: { strikeLPM: 5.46, strikeAccuracy: 55.15, takedownAccuracy: 40.0, koPercentage: 32, tkoPercentage: 32 },
    },
    home: {
      abbr: "RODRIGUEZ", name: "Yair Rodriguez", record: "20-5-0",
      headshot: "https://a.espncdn.com/i/headshots/mma/players/full/3155420.png",
      nickname: "El Pantera", age: 33, height: "5' 11\"", reach: "71\"", stance: "Orthodox",
      stats: { strikeLPM: 4.65, strikeAccuracy: 47.0, takedownAccuracy: 28.0, koPercentage: 25, tkoPercentage: 15 },
    },
    ufc: {
      event_name: "UFC Fight Night: Rodriguez vs. Garcia",
      weight_class: "Featherweight",
      scheduled_rounds: 5,
      card_segment: "Main Event",
      card_order: 0,
      venue: "American Airlines Center, Dallas, TX",
    },
    proj: { home_score: null, away_score: null, margin_home: null, total: 3.45, home_win_prob: 0.44 },
    result: completed ? { home_score: 1, away_score: 0, winner_side: "home", round: 2, clock: "2:30", total_rounds: 1.5, method: "Final" } : null,
    markets: [
      {
        market: "moneyline",
        side_labels: { a: "GARCIA", b: "RODRIGUEZ" },
        model: { line: null, prob_a: 0.56, prob_b: 0.44, proj_value: 0.44 },
        consensus: { line: null, fair_prob_a: 0.55, fair_prob_b: 0.45, n_books: 1, books: ["DraftKings"] },
        best: [
          { side: "GARCIA", book: "draftkings", book_display: "DraftKings", line: null, price: -135 },
          { side: "RODRIGUEZ", book: "draftkings", book_display: "DraftKings", line: null, price: 115 },
        ],
        books: [{ book: "DraftKings", a: { line: null, price: -135 }, b: { line: null, price: 115 }, stale: false }],
      },
      {
        market: "total",
        total_probability_order: "over_under",
        side_labels: { a: "over", b: "under" },
        model: { line: 3.45, prob_a: 0.68, prob_b: 0.32, proj_value: 3.45 },
        consensus: { line: 2.5, fair_prob_a: 0.53, fair_prob_b: 0.47, n_books: 1, books: ["DraftKings"] },
        best: [
          { side: "over", book: "draftkings", book_display: "DraftKings", line: 2.5, price: -115 },
          { side: "under", book: "draftkings", book_display: "DraftKings", line: 2.5, price: -105 },
        ],
        books: [{ book: "DraftKings", a: { line: 2.5, price: -115 }, b: { line: 2.5, price: -105 }, stale: false }],
      },
    ],
    drivers: ["Fighter rating leans Steve Garcia (56% win chance vs Yair Rodriguez)."],
  };
}

test("UFC is registered with a cool neutral badge color and rounds unit", () => {
  assert.ok(t.SPORTS.includes("ufc"));
  const [label, color] = t.sportStyle("ufc");
  assert.equal(label, "UFC");
  assert.equal(color, "#43506c");
  assert.equal(t.unitOf("ufc"), "rounds");
  assert.equal(t.matchupName(sampleUfcBout()), "Steve Garcia vs Yair Rodriguez");
});

test("UFC fight card renders headshots, records, win prob bar, and omits spreads", () => {
  const bout = sampleUfcBout(false);
  t.state.data = { meta: { sports: ["ufc"] }, slate: [bout], recent: [] };
  const html = t.board("UFC", [bout], "Upcoming");
  assert.ok(html.includes("Steve Garcia"));
  assert.ok(html.includes("Yair Rodriguez"));
  assert.ok(html.includes("19-5-0"));
  assert.ok(html.includes("Main Event"));
  assert.ok(html.includes("Featherweight"));
  assert.ok(html.includes("ufc-prob-track"));
  assert.ok(html.includes("3023804.png"));
  assert.ok(!/Home spread/i.test(html));
  assert.ok(!/(paper|bankroll|stake)/i.test(html));
});

test("UFC Deep Dive renders Tale of the Tape, moneyline shopper, and What-If without spread slider", () => {
  const bout = sampleUfcBout(false);
  t.state.data = { meta: { sports: ["ufc"] }, slate: [bout], recent: [] };
  const key = "ufc:" + bout.event_id, tab = (k) => { t.state.gameTab[key] = k; return t.gameDetail(bout, false, false); }, html = tab("stats") + tab("books"); t.state.gameTab = {};
  assert.ok(html.includes("Tale of the tape"));
  assert.ok(html.includes("Sig. strikes / min"));
  assert.ok(html.includes("5.46"));
  assert.ok(html.includes("What-if win probability"));
  assert.ok(html.includes('data-act="wf-ufc"'));
  assert.ok(!html.includes("Home spread to test"));
  assert.ok(!/(paper|bankroll|stake)/i.test(html));
});

test("UFC fighter profile page and Stats table render cleanly", () => {
  const bout = sampleUfcBout(false);
  t.state.data = { meta: { sports: ["ufc"] }, slate: [bout], recent: [] };
  t.state.teams = {
    sports: {
      ufc: {
        teams: [{ abbr: "GARCIA", name: "Steve Garcia", record: "19-5-0", w: 19, l: 5, weight_class: "Featherweight", reach: "75\"", slpm: 5.46, sacc: 55.15, tdacc: 40 }],
      },
    },
  };
  t.state.teamFiles = { ufc: { data: { teams: { GARCIA: { ...bout.away, games: [["2026-08-10", "OPPONENT", 1, 1, 0, "Final", 1, "2:15"]] } } } } };
  t.state.teamSport = "ufc";

  const statsHtml = t.renderStats();
  assert.ok(statsHtml.includes("UFC fighters"));
  assert.ok(statsHtml.includes("Steve Garcia"));

  const profHtml = t.renderUfcFighter("GARCIA");
  assert.ok(profHtml.includes("Mean Machine"));
  assert.ok(profHtml.includes("Southpaw"));
  assert.ok(profHtml.includes("Upcoming bout"));
  assert.ok(profHtml.includes("Recent UFC bouts"));
  assert.ok(!/(paper|bankroll|stake)/i.test(profHtml));
});

test("UFC Results grades win probability and elapsed rounds without spread", () => {
  const done = sampleUfcBout(true);
  t.state.data = { meta: { sports: ["ufc"] }, slate: [], recent: [done] };
  const d = t.rcData("ufc");
  const markets = d.rows.map((r) => r.m).sort();
  assert.deepEqual(Array.from(markets), ["total", "win"]);
  const totRow = d.rows.find((r) => r.m === "total");
  assert.equal(totRow.actual, 1.5);
  const g = t.gradeGame(done);
  assert.deepEqual(Array.from(g.rows.map((r) => r.k)), ["total", "win"]);
  assert.equal(errors.length, 0);
});
