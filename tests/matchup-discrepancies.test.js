"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function load() {
  const src = fs.readFileSync(path.join(__dirname, "..", "app.js"), "utf8");
  const errors = [];
  const sandbox = { document: { readyState: "loading", addEventListener() {} }, console: { ...console, error: (...a) => errors.push(a) }, Date, Intl, Math };
  vm.runInNewContext(src.replace(/\}\)\(\);\s*$/, "globalThis.test={state,gameDetail,matchupDiscrepancies,mdDiscrepancies,MD_THRESHOLDS,mdGapTier,plays,slip};})();"), sandbox);
  const t = sandbox.test;
  t.state.data = { meta: { generated_at_et: new Date().toISOString(), client_total_order: "verified" }, slate: [], consolidated_discrepancies: [] };
  return { t, errors };
}
function game(sport = "soccer", o = {}) {
  return Object.assign({
    sport, event_id: "1", start_utc: new Date(Date.now() + 3 * 36e5).toISOString(), status: "Scheduled",
    data_quality_badge: "good", model_weight: { spread: 0, total: 0, moneyline: 0 },
    away: { abbr: "CHE", name: "Chelsea", short_name: "Chelsea", logo: "https://a.espncdn.com/i/teamlogos/soccer/500/363.png" },
    home: { abbr: "COV", name: "Coventry", short_name: "Coventry", logo: "https://a.espncdn.com/i/teamlogos/soccer/500/388.png" },
    proj: { away_score: 2.12, home_score: 1.5, total: 3.62, margin_home: -0.62, away_win_prob: .5125, draw_prob: .2222, home_win_prob: .2653 },
    markets: [
      { market: "total", total_probability_order: "over_under", model: { prob_a: .7027, prob_b: .2973 }, consensus: { line: 2.5, fair_prob_a: .5954, fair_prob_b: .4046 }, books: [] },
      { market: "spread", model: {}, consensus: { line: .5 }, books: [] },
      { market: "moneyline", three_way: sport === "soccer", model: {}, consensus: { fair_prob_a: .5857, fair_prob_draw: .2258, fair_prob_b: .1885 }, books: [] }
    ],
    suspects: [], alerts: []
  }, o);
}
function setup(g, signals = []) {
  const x = load();
  x.t.state.data.slate = [g];
  x.t.state.data.consolidated_discrepancies = signals;
  return x;
}
const plain = h => h.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const rows = (t, g) => JSON.parse(JSON.stringify(t.mdDiscrepancies(g)));

test("Chelsea vs Coventry shows the total gap at the top as a Russdex lean", () => {
  const g = game(), { t, errors } = setup(g), before = JSON.stringify(t.state.data);
  const h = t.gameDetail(g, false, false), text = plain(h);
  assert.match(text, /Where Russdex differs/);
  assert.match(text, /Total · Russdex lean Over 2\.5 Largest gap Russdex 3\.6 Line 2\.5 Gap 1\.1 goals/);
  assert.match(text, /Moneyline · Russdex lean Coventry moneyline Russdex rates them higher than the market Medium gap Russdex 27% Market 19% Gap 7\.7/);
  assert.match(text, /Soccer isn't included|Soccer isn&#39;t included/);
  assert.ok(h.indexOf("md-section") < h.indexOf('class="forecast-overview"'));
  assert.match(h, /388\.png/);
  assert.doesNotMatch(h, /md-plays|Official play/);
  assert.doesNotMatch(plain(h.match(/<section class="md-section"[\s\S]*?<\/section>/)[0]), /\b(paper|bankroll|stake|model)\b/i);
  assert.equal(JSON.stringify(t.state.data), before);
  assert.deepEqual(errors, []);
});

test("each sport highlights only gaps at or above its own thresholds", () => {
  const { t } = load();
  const sports = Object.keys(t.MD_THRESHOLDS);
  assert.deepEqual(sports.sort(), ["mlb", "nba", "ncaab", "ncaaf", "nfl", "nhl", "soccer", "ufc"].sort());
  for (const sport of sports) {
    for (const kind of ["total", "spread"]) {
      if (kind === "spread" && ["nhl", "mlb", "ufc"].includes(sport)) continue;
      const th = t.MD_THRESHOLDS[sport][kind];
      for (const sign of [1, -1]) {
        const g = game(sport);
        g.markets = g.markets.filter(m => m.market === kind);
        if (kind === "total") { g.markets[0].consensus.line = 10; g.markets[0].model = {}; g.proj.total = 10 + sign * (th - .01); }
        else { g.markets[0].consensus.line = -2; g.proj.margin_home = 2 + sign * (th - .01); }
        assert.equal(rows(t, g).length, 0, sport + " " + kind + " below threshold");
        if (kind === "total") g.proj.total = 10 + sign * th;
        else g.proj.margin_home = 2 + sign * th;
        const r = rows(t, g);
        assert.equal(r.length, 1, sport + " " + kind + " at threshold");
        assert.equal(r[0].side, kind === "total" ? (sign > 0 ? "over" : "under") : (sign > 0 ? "COV" : "CHE"));
        const unit = ["soccer", "nhl"].includes(sport) ? "goals" : sport === "mlb" ? "runs" : sport === "ufc" ? "rounds" : "points";
        assert.ok(r[0].gapText.includes(th === 1 ? unit.slice(0, -1) : unit), r[0].gapText);
      }
    }
  }
});

test("moneylines include draws and UFC fighters; fixed puck and run lines use cover chances", () => {
  const g = game(), { t } = setup(g);
  g.markets = [g.markets[2]];
  g.proj.draw_prob = .30;
  let r = rows(t, g);
  assert.equal(r.length, 1);
  g.proj.home_win_prob = .20;
  r = rows(t, g);
  assert.equal(r[0].side, "DRAW");
  assert.equal(r[0].title, "Draw moneyline");
  assert.equal(r[0].cue, "Russdex rates it higher than the market");
  assert.match(plain(t.gameDetail(g, false, false)), /Draw moneyline Russdex rates it higher than the market (Smaller|Modest|Medium|Larger|Largest) gap/);

  const u = game("ufc");
  u.proj = { home_win_prob: .60 };
  u.markets = [{ market: "moneyline", model: { prob_a: .40, prob_b: .60 }, consensus: { fair_prob_a: .48, fair_prob_b: .52 } }];
  r = rows(t, u);
  assert.equal(r.length, 1);
  assert.equal(r[0].title, "Coventry moneyline");
  assert.equal(r[0].cue, "Russdex rates them higher than the market");
  u.proj.home_win_prob = .55; u.markets[0].model = { prob_a: .45, prob_b: .55 };
  assert.equal(rows(t, u).length, 0);

  for (const sport of ["nhl", "mlb"]) {
    const h = game(sport);
    h.proj.margin_home = -.2;
    h.markets = [{ market: "spread", model: { prob_a: .34, prob_b: .66 }, consensus: { line: 1.5, fair_prob_a: .35, fair_prob_b: .65 } }];
    assert.equal(rows(t, h).length, 0);
    h.markets[0].model = { prob_a: .45, prob_b: .55 };
    r = rows(t, h);
    assert.equal(r.length, 1);
    assert.equal(r[0].side, "CHE");
    assert.match(r[0].title, /Chelsea −1\.5/);
    assert.equal(r[0].ours, "45%");
    assert.equal(r[0].lineText, "35%");
    h.markets[0].model = { prob_a: null, prob_b: null };
    assert.equal(rows(t, h).length, 0);
  }
});

test("excluded sports and untrusted projections are labeled as leans", () => {
  for (const sport of ["soccer", "ufc", "ncaaf", "ncaab", "nba"]) {
    const g = game(sport);
    g.proj.total = 30;
    if (sport !== "nba") g.model_weight = { total: .5, spread: .5, moneyline: .5 };
    const { t } = setup(g);
    const h = t.gameDetail(g, false, false);
    assert.match(h, /Russdex lean/);
    assert.doesNotMatch(h, /md-plays/);
  }
  const trusted = game("nba", { model_weight: { total: .5, spread: .5, moneyline: .5 } });
  trusted.proj.total = 30;
  const { t } = setup(trusted);
  const h = t.gameDetail(trusted, false, false);
  assert.match(h, /Russdex difference/);
  assert.doesNotMatch(h, /md-plays/);
});

test("degraded, stale, suspect and missing data are flagged or skipped", () => {
  let g = game("soccer", { data_quality_badge: "degraded", data_quality_reasons: ["league_injuries"] });
  let x = setup(g), h = x.t.gameDetail(g, false, false);
  assert.match(h, /md-card md-flagged/);
  assert.match(h, /dq-note"><b>Less certain than usual\.<\/b> The injury report is missing\./);

  g = game("soccer", { suspects: [{ market: "total", quarantine_reason: "Model and market disagree <script>" }] });
  x = setup(g);
  let r = rows(x.t, g);
  assert.equal(r.find(a => a.market === "total").flags.length, 1);
  assert.equal(r.find(a => a.market === "moneyline").flags.length, 0);
  h = x.t.gameDetail(g, false, false);
  assert.match(h, /Flagged for review: Russdex and market disagree &lt;script&gt;/);
  assert.doesNotMatch(h, /<script>/);

  g = game();
  g.markets[0].books = [{ book: "DraftKings", stale: true }];
  x = setup(g);
  assert.match(rows(x.t, g).find(a => a.market === "total").flags.join(" "), /out of date/);

  g = game("soccer", { carried_snapshot: true });
  x = setup(g);
  assert.match(rows(x.t, g)[0].flags.join(" "), /earlier update/);

  g = game();
  x = setup(g);
  x.t.state.data.meta.generated_at_et = new Date(Date.now() - 3 * 36e5).toISOString();
  assert.match(rows(x.t, g)[0].flags.join(" "), /out of date/);

  g = game();
  g.markets[0].model.prob_a = .95;
  x = setup(g);
  assert.match(rows(x.t, g).find(a => a.market === "total").flags.join(" "), /Unusually large/);

  g = game("soccer", { markets: [], data_quality_badge: "missing_odds" });
  x = setup(g);
  assert.equal(rows(x.t, g).length, 0);
  assert.doesNotMatch(x.t.gameDetail(g, false, false), /md-card/);

  g = game();
  g.proj = { total: null, margin_home: null };
  x = setup(g);
  assert.equal(rows(x.t, g).length, 0);
});

test("existing plays and Price Watch opportunities appear first with their existing strength", () => {
  const g = game("nba");
  g.proj.total = 230; g.proj.margin_home = 2;
  g.markets = [{
    market: "moneyline", side_labels: { a: "CHE", b: "COV" }, model: {},
    consensus: { fair_prob_a: .5, fair_prob_b: .5 },
    books: [
      { book: "DraftKings", a: { price: -110 }, b: { price: -110 }, stale: false },
      { book: "FanDuel", a: { price: -110 }, b: { price: -110 }, stale: false },
      { book: "BetMGM", a: { price: 105 }, b: { price: -125 }, stale: false }
    ]
  }];
  const signal = { sport: "nba", event_id: "1", market: "total", side: "over", line: 220, price: -110, book: "FanDuel", tier: "actionable", dq: "good", p_indep: .55, p_market: .5, ev_cons: .02, stake_fraction: .01 };
  const { t, errors } = setup(g, [signal]);
  const selected = t.plays("all");
  assert.ok(selected.some(p => p.kind === "gap"), "fixture has a Price Watch opportunity");
  const h = t.gameDetail(g, false, false);
  assert.match(h, /Official play/);
  assert.match(h, /Price Watch/);
  assert.ok(h.indexOf("md-plays") < h.indexOf('class="forecast-overview"'));
  for (const p of selected) assert.ok(h.includes(t.slip(p, "game")));
  assert.match(h, /class="slip-stub s3"/);
  assert.equal((h.match(/class="slip"/g) || []).length, selected.length);
  assert.deepEqual(errors, []);
});

test("live, finished and cancelled games do not show pregame differences", () => {
  const g = game(), { t } = setup(g);
  assert.doesNotMatch(t.gameDetail(g, false, true), /md-section|md-plays/);
  g.status = "STATUS_POSTPONED";
  assert.doesNotMatch(t.gameDetail(g, false, false), /md-section|md-plays/);
  g.status = "Final"; g.result = { away_score: 1, home_score: 1 };
  assert.doesNotMatch(t.gameDetail(g, true, false), /md-section|md-plays/);
});

test("moneyline headlines describe value against the market, never a predicted winner", () => {
  let checked = 0;
  for (const sport of ["soccer", "ufc", "nba", "nfl", "nhl", "mlb", "ncaaf", "ncaab"]) {
    const g = game(sport), { t } = setup(g);
    const h = t.gameDetail(g, false, false);
    const ml = h.match(/<article class="md-card[^"]*" data-md-market="moneyline"[^>]*>[\s\S]*?<\/article>/);
    if (!ml) continue;
    checked++;
    assert.doesNotMatch(plain(ml[0]), /to win/, sport);
    assert.match(plain(ml[0]), /moneyline Russdex rates (them|it) higher than the market/, sport);
  }
  assert.ok(checked >= 1);
  const g = game(), { t } = setup(g);
  assert.doesNotMatch(plain(t.gameDetail(g, false, false)), /Coventry to win/);
});

function earlyNba(o = {}) {
  const books = ["BetMGM", "Caesars", "DraftKings", "FanDuel"].map(book => ({ book, a: { line: 233.5, price: -112 }, b: { line: 233.5, price: -105 }, stale: false }));
  const g = game("nba", Object.assign({ movement: { total_open: 233.5, total_now: 233.5 } }, o));
  g.proj = Object.assign({}, g.proj, { total: 226.87, margin_home: 0, away_win_prob: .5, home_win_prob: .5 });
  g.markets = [{ market: "total", total_probability_order: "over_under", model: {}, consensus: { line: 233.5, fair_prob_a: .49, fair_prob_b: .51 }, books }];
  return g;
}

test("an early total shown as an official play is not repeated, and the section hides when nothing else differs", () => {
  const g = earlyNba(), { t, errors } = setup(g);
  assert.ok(t.plays("all").some(p => p.kind === "early"), "fixture has the early total official play");
  const h = t.gameDetail(g, false, false);
  assert.match(h, /Official play/);
  assert.match(h, /Under 233\.5/);
  assert.equal(rows(t, g).length, 1, "the total difference itself is still computed");
  assert.doesNotMatch(h, /Where Russdex differs|md-section|Russdex lean/);
  assert.deepEqual(errors, []);
});

test("other markets stay visible when only the total is an official play", () => {
  const g = earlyNba();
  g.proj.home_win_prob = .62; g.proj.away_win_prob = .38;
  g.markets.push({ market: "moneyline", model: {}, consensus: { fair_prob_a: .5, fair_prob_b: .5 }, books: [] });
  const { t } = setup(g);
  assert.ok(t.plays("all").some(p => p.kind === "early"));
  const h = t.gameDetail(g, false, false);
  assert.match(h, /Where Russdex differs/);
  assert.doesNotMatch(h, /data-md-market="total"/);
  assert.match(h, /data-md-market="moneyline"/);
});

test("Price Watch plays do not hide a game market difference", () => {
  const g = game("nba");
  g.proj.total = 230;
  g.markets.push({
    market: "moneyline", side_labels: { a: "CHE", b: "COV" }, model: {}, consensus: { fair_prob_a: .5, fair_prob_b: .5 },
    books: [
      { book: "DraftKings", a: { price: -110 }, b: { price: -110 }, stale: false },
      { book: "FanDuel", a: { price: -110 }, b: { price: -110 }, stale: false },
      { book: "BetMGM", a: { price: 105 }, b: { price: -125 }, stale: false }
    ]
  });
  const { t } = setup(g);
  assert.ok(t.plays("all").some(p => p.kind === "gap"), "fixture has a Price Watch opportunity");
  const h = t.gameDetail(g, false, false);
  assert.match(h, /Price Watch/);
  assert.doesNotMatch(h, /Official play/);
  assert.match(h, /data-md-market="total"/);
});

test("a consolidated official pick on a game market is not repeated", () => {
  const g = game("nfl");
  g.proj.total = 40;
  g.markets = [{ market: "total", total_probability_order: "over_under", model: {}, consensus: { line: 45.5 }, books: [] }];
  const pick = { sport: "nfl", event_id: "1", market: "total", side: "under", line: 45.5, price: -110, book: "FanDuel", tier: "actionable", dq: "good", p_indep: .6, p_market: .5, ev_cons: .03, stake_fraction: .01 };
  assert.match(setup(g).t.gameDetail(g, false, false), /data-md-market="total"/);
  const x = setup(g, [pick]);
  const h = x.t.gameDetail(g, false, false);
  assert.match(h, /md-official/, "fixture shows the consolidated pick as an official play");
  assert.doesNotMatch(h, /md-section/);
});

test("gap-size tiers use the sport and market threshold, and the Hornets-sized moneyline gap is green", () => {
  const { t } = load();
  assert.equal(typeof t.mdGapTier, "function");
  assert.deepEqual([1, 1.14, 1.15, 1.34, 1.35, 1.54, 1.55, 1.6, 1.99, 2, 3.5].map(t.mdGapTier), [1, 1, 2, 2, 3, 3, 4, 4, 4, 5, 5]);
  // 8.0 percentage points against the 5 point moneyline threshold is 1.6x: tier 4, the green.
  assert.equal(t.mdGapTier(8 / 5), 4);
});

test("cards carry a gap-size tier color and label, with a Smaller gap to Largest gap key", () => {
  const g = game(), { t } = setup(g);
  const h = t.gameDetail(g, false, false);
  assert.match(h, /class="md-key"[^>]*aria-label="Gap size, from smaller gap in muted green to largest gap in bright green/);
  assert.match(h, /Smaller gap<\/span>.*Largest gap<\/span>/);
  assert.match(h, /<article class="md-card md-t5" data-md-market="total" data-md-tier="5">/);
  assert.match(h, /<article class="md-card md-t3" data-md-market="moneyline" data-md-tier="3">/);
  assert.match(h, /Russdex lean/);
  assert.doesNotMatch(plain(h.match(/<section class="md-section"[\s\S]*?<\/section>/)[0]), /strongest|weakest|best play/i);
  assert.doesNotMatch(h, /md-big/);
});

test("difference cards are sorted largest gap first", () => {
  const g = game(), { t } = setup(g);
  const h = t.gameDetail(g, false, false);
  assert.ok(h.indexOf('data-md-market="total"') < h.indexOf('data-md-market="moneyline"'), "1.1 goals (2.2x) comes before 7.7 points (1.5x)");
  const scores = rows(t, g).map(r => r.score);
  assert.deepEqual(scores, scores.slice().sort((a, b) => b - a));
});

test("degraded or suspect cards get no tier color", () => {
  let g = game("soccer", { data_quality_badge: "degraded", data_quality_reasons: ["league_injuries"] });
  let h = setup(g).t.gameDetail(g, false, false);
  assert.match(h, /md-card md-flagged/);
  assert.doesNotMatch(h, /md-t[1-5]\b|data-md-tier|class="md-tier"|class="md-key"/);

  g = game("soccer", { suspects: [{ market: "total", quarantine_reason: "check" }] });
  h = setup(g).t.gameDetail(g, false, false);
  const total = h.match(/<article class="md-card[^"]*" data-md-market="total"[^>]*>/)[0];
  assert.match(total, /md-flagged/);
  assert.doesNotMatch(total, /md-t\d|data-md-tier/);
  assert.match(h, /data-md-market="moneyline" data-md-tier="\d"/, "unflagged cards on the same game keep their color");
  assert.match(h, /class="md-key"/);
});

test("matchup overview hides only the short line-movement warning when the full warning is above it", () => {
  function moving(o = {}) {
    const g = game("ncaaf", Object.assign({
      data_quality_badge: "limited",
      availability_adjustment: { replacement_qbs: [{ name: "Briggs Cherry", team: "LOU", replaces: "Lincoln Kienholz", confirmed: false }] },
      movement: { spread_open: 1.5 },
      carried_snapshot: true,
      pricedAt: Date.now() - 24 * 60 * 60000
    }, o));
    g.proj.margin_home = -0.5;
    g.proj.away_win_prob = .31;
    g.proj.home_win_prob = .69;
    g.markets = [
      { market: "spread", model: {}, consensus: { line: -11.5 }, books: [] },
      { market: "moneyline", model: {}, consensus: { fair_prob_a: .17, fair_prob_b: .83 }, books: [] }
    ];
    return g;
  }
  const short = "The line moved a lot and we may be missing something.";
  const g = moving();
  const { t, errors } = setup(g);
  const before = JSON.stringify(g);
  const h = t.gameDetail(g, false, false);
  assert.match(h, /<b>We may be missing something\.<\/b>/);
  assert.ok(!h.includes(short));
  assert.match(h, /Less certain than usual\.<\/b> Briggs Cherry should start for LOU in place of Lincoln Kienholz/);
  assert.match(h, /This forecast is from an earlier update\./);
  assert.match(h, /Prices may be out of date\./);
  assert.match(h, /md-flagged/);
  assert.equal(JSON.stringify(g), before);
  assert.ok(t.matchupDiscrepancies(g, [], []).includes(short), "standalone section keeps the short warning");
  assert.deepEqual(errors, []);

  // Weather alone does not explain a line movement.
  const stormy = moving({ proj: Object.assign({}, g.proj, { line_pull: { margin: 1 } }) });
  stormy.football_challenger = { weather: { status: "outdoor", wind_speed_10m: 25 } };
  let x = setup(stormy);
  let html = x.t.gameDetail(stormy, false, false);
  assert.match(html, /Earlier market-adjusted snapshot\./);
  assert.match(html, /Bad weather:/);
  assert.ok(html.includes(short));

  const both = moving();
  both.football_challenger = { weather: { status: "outdoor", wind_speed_10m: 25 } };
  x = setup(both);
  html = x.t.gameDetail(both, false, false);
  assert.match(html, /Bad weather:/);
  assert.match(html, /We may be missing something\./);
  assert.ok(!html.includes(short));

  // If no other common warning remains, remove the empty warning paragraph.
  const only = moving({ data_quality_badge: "good", availability_adjustment: {}, carried_snapshot: false, pricedAt: Date.now() });
  x = setup(only);
  html = x.t.gameDetail(only, false, false);
  assert.match(html, /We may be missing something\./);
  assert.doesNotMatch(html, /md-common/);
  assert.ok(!html.includes(short));

  // Other warning variants remain unchanged.
  const distinct = moving({ data_quality_badge: "missing_odds", movement: {} });
  x = setup(distinct);
  html = x.t.gameDetail(distinct, false, false);
  assert.doesNotMatch(html, /We may be missing something\./);
  assert.match(html, /Some odds are missing\./);
  assert.match(html, /This forecast is from an earlier update\./);
  assert.match(html, /Prices may be out of date\./);

  const unknown = moving({ data_quality_badge: null, movement: {} });
  x = setup(unknown);
  assert.match(x.t.gameDetail(unknown, false, false), /Data quality is unknown\./);

  const qb = moving({ data_quality_badge: "good", carried_snapshot: false, pricedAt: Date.now(), movement: {},
    availability_adjustment: { replacement_qbs: [{ name: "Briggs Cherry", team: "LOU", replaces: "Lincoln Kienholz", confirmed: false, others: ["Davin Wydner"] }] } });
  x = setup(qb);
  assert.match(x.t.gameDetail(qb, false, false), /We don’t know which quarterback starts\./);
});
