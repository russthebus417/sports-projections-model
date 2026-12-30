const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const fixedClock = require("./fixed-clock");

const REPO = path.resolve(__dirname, "..");
const FixtureDate = fixedClock("2026-12-30T17:00:00Z");
const FIXED_NOW_MS = FixtureDate.now();

function freshEnv() {
  const store = new Map();
  global.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); }
  };
  delete require.cache[require.resolve(path.join(REPO, "pick-hit-chance.js"))];
  delete require.cache[require.resolve(path.join(REPO, "parlays.js"))];
  require(path.join(REPO, "pick-hit-chance.js"));
  require(path.join(REPO, "parlays.js"));
  return { Parlays: global.RussdexParlays, PickHit: global.RussdexPickHit, store };
}

function makeGame(id, sport, away, home, opts = {}) {
  const startMs = opts.startMs != null ? opts.startMs : FIXED_NOW_MS + 3 * 3600 * 1000;
  return {
    sport,
    event_id: id,
    status: opts.status || "STATUS_SCHEDULED",
    start_utc: new FixtureDate(startMs).toISOString(),
    data_quality_badge: opts.dq || "good",
    carried_snapshot: !!opts.carried,
    suspects: opts.suspects || [],
    alerts: opts.alerts || [],
    away: { abbr: away, name: away + " Team", logo: "https://example.com/" + away + ".png" },
    home: { abbr: home, name: home + " Team", logo: "https://example.com/" + home + ".png" },
    markets: opts.markets || []
  };
}

test("parlay odds conversion and leg combination math", () => {
  const { Parlays } = freshEnv();
  assert.equal(Parlays.americanToDecimal(150), 2.5);
  assert.equal(Parlays.americanToDecimal(-110).toFixed(4), "1.9091");
  assert.equal(Parlays.decimalToAmerican(2.5), 150);
  assert.equal(Parlays.decimalToAmerican(5.0), 400);
  assert.equal(Parlays.decimalToAmerican(1.5), -200);

  const c = Parlays.combineLegs([
    { price: 150, book: "fanduel", russdex_prob: 0.45 },
    { price: 100, book: "fanduel", russdex_prob: 0.55 }
  ], 2);
  assert.equal(c.decimal, 5);
  assert.equal(c.price, 400);
  assert.equal(c.bookLabel, "FanDuel");
  assert.equal(c.profitUnits, 8);
  assert.equal(c.payoutUnits, 10);
  assert.ok(Math.abs(c.russdexProb - 0.2475) < 1e-9);
  assert.ok(Math.abs(c.ev - (0.2475 * 5 - 1)) < 1e-9);

  const mixed = Parlays.combineLegs([
    { price: -110, book: "fanduel" },
    { price: -110, book: "draftkings" }
  ], 1);
  assert.equal(mixed.bookLabel, "Mixed");
});

test("parlay slip enforces one leg per game, 8-leg cap, and persists", () => {
  const { Parlays, store } = freshEnv();
  Parlays.clearSlip();

  Parlays.addLeg({ game_id: "nba:1", sport: "nba", away_abbr: "BOS", home_abbr: "NYK", market: "moneyline", side: "BOS", price: -120, book: "FanDuel" });
  Parlays.addLeg({ game_id: "nba:1", sport: "nba", away_abbr: "BOS", home_abbr: "NYK", market: "total", side: "over", line: 220.5, price: -110, book: "FanDuel" });
  assert.equal(Parlays.getSlip().legs.length, 1, "second leg on same game must replace existing leg");
  assert.equal(Parlays.getSlip().legs[0].market, "total");

  for (let i = 2; i <= 8; i++) {
    const r = Parlays.addLeg({ game_id: "nba:" + i, sport: "nba", away_abbr: "A" + i, home_abbr: "H" + i, market: "moneyline", side: "A" + i, price: 110, book: "FanDuel" });
    assert.equal(r.ok, true);
  }
  assert.equal(Parlays.getSlip().legs.length, 8);
  const ninth = Parlays.addLeg({ game_id: "nba:9", sport: "nba", away_abbr: "A9", home_abbr: "H9", market: "moneyline", side: "A9", price: 110, book: "FanDuel" });
  assert.equal(ninth.ok, false);
  assert.equal(Parlays.getSlip().legs.length, 8);

  assert.ok(store.get("dsc_parlay_slip_v1"), "slip should persist to localStorage");
  Parlays.removeLeg("nba:1");
  assert.equal(Parlays.getSlip().legs.length, 7);
});

test("+EV parlay suggestions prefer same sportsbook and enforce guardrails", () => {
  const { Parlays } = freshEnv();
  const g1 = makeGame("1", "nba", "BOS", "NYK", {
    markets: [{
      market: "total",
      side_labels: { a: "over", b: "under" },
      model: { prob_a: 0.58, prob_b: 0.42 },
      consensus: { line: 220.5, n_books: 5 },
      books: [
        { book: "fanduel", a: { line: 220.5, price: -105 }, b: { line: 220.5, price: -115 }, stale: false },
        { book: "draftkings", a: { line: 220.5, price: -110 }, b: { line: 220.5, price: -110 }, stale: false }
      ]
    }]
  });
  const g2 = makeGame("2", "nhl", "EDM", "TOR", {
    markets: [{
      market: "total",
      side_labels: { a: "over", b: "under" },
      model: { prob_a: 0.57, prob_b: 0.43 },
      consensus: { line: 6.5, n_books: 4 },
      books: [
        { book: "fanduel", a: { line: 6.5, price: -102 }, b: { line: 6.5, price: -118 }, stale: false }
      ]
    }]
  });
  const gDegraded = makeGame("3", "nba", "MIA", "CHI", {
    dq: "degraded",
    markets: [{
      market: "moneyline", side_labels: { a: "MIA", b: "CHI" },
      model: { prob_a: 0.60, prob_b: 0.40 }, consensus: { n_books: 4 },
      books: [{ book: "fanduel", a: { price: 100 }, b: { price: -120 }, stale: false }]
    }]
  });
  const gSuspect = makeGame("4", "nba", "LAL", "GSW", {
    suspects: [{ market: "moneyline", reason: "outlier" }],
    markets: [{
      market: "moneyline", side_labels: { a: "LAL", b: "GSW" },
      model: { prob_a: 0.60, prob_b: 0.40 }, consensus: { n_books: 4 },
      books: [{ book: "fanduel", a: { price: 100 }, b: { price: -120 }, stale: false }]
    }]
  });
  const gOutlier = makeGame("5", "ufc", "F1", "F2", {
    markets: [{
      market: "moneyline", side_labels: { a: "F1", b: "F2" },
      model: { prob_a: 0.35, prob_b: 0.65 }, consensus: { n_books: 3 },
      books: [{ book: "fanduel", a: { price: 450 }, b: { price: -600 }, stale: false }]
    }]
  });
  const gStale = makeGame("6", "nba", "PHX", "DEN", {
    markets: [{
      market: "moneyline", side_labels: { a: "PHX", b: "DEN" },
      model: { prob_a: 0.58, prob_b: 0.42 }, consensus: { n_books: 4 },
      books: [{ book: "fanduel", a: { price: 100 }, b: { price: -120 }, stale: true }]
    }]
  });

  const list = Parlays.buildEvParlays([g1, g2, gDegraded, gSuspect, gOutlier, gStale], { nowMs: FIXED_NOW_MS });
  assert.equal(list.length, 1);
  assert.equal(list[0].same_book, true);
  assert.equal(list[0].book, "FanDuel");
  assert.equal(list[0].leg_count, 2);
  assert.ok(list[0].ev > 0.20 && list[0].ev < 0.35);

  const html = Parlays.renderEvSection([g1, g2], { nowMs: FIXED_NOW_MS });
  assert.match(html, /\+EV Parlays/);
  assert.match(html, /Load into slip/);
  assert.match(html, /parlay-team-logo/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);

  const emptyHtml = Parlays.renderEvSection([gDegraded, gSuspect, gOutlier, gStale], { nowMs: FIXED_NOW_MS });
  assert.match(emptyHtml, /No \+EV parlays qualify right now/);
});

test("computeParlayHitChance combines per-leg probabilities and handles settled legs", () => {
  const { Parlays, PickHit } = freshEnv();
  const g1 = makeGame("g1", "nba", "BOS", "NYK", {
    markets: [{ market: "moneyline", side_labels: { a: "BOS", b: "NYK" }, model: { prob_a: 0.60, prob_b: 0.40 } }]
  });
  const g2 = makeGame("g2", "nhl", "EDM", "TOR", {
    markets: [{ market: "moneyline", side_labels: { a: "EDM", b: "TOR" }, model: { prob_a: 0.50, prob_b: 0.50 } }]
  });

  const pendingParlay = {
    status: "pending",
    legs: [
      { game_id: "nba:g1", sport: "nba", market: "moneyline", side: "BOS", away_abbr: "BOS", home_abbr: "NYK", status: "pending", price: -140 },
      { game_id: "nhl:g2", sport: "nhl", market: "moneyline", side: "EDM", away_abbr: "EDM", home_abbr: "TOR", status: "pending", price: 100 }
    ]
  };
  const info = Parlays.computeParlayHitChance(pendingParlay, { games: [g1, g2] });
  assert.ok(info && info.pct === 30, "0.60 * 0.50 should be 30%, got " + JSON.stringify(info));
  const bar = PickHit.renderHitBar(info, false);
  assert.match(bar, /30% to hit/);

  const oneWon = {
    status: "pending",
    legs: [
      Object.assign({}, pendingParlay.legs[0], { status: "won" }),
      pendingParlay.legs[1]
    ]
  };
  assert.equal(Parlays.computeParlayHitChance(oneWon, { games: [g1, g2] }).pct, 50);

  const oneLost = {
    status: "pending",
    legs: [
      Object.assign({}, pendingParlay.legs[0], { status: "lost" }),
      pendingParlay.legs[1]
    ]
  };
  assert.equal(Parlays.computeParlayHitChance(oneLost, { games: [g1, g2] }).pct, 0);
});

test("parlays.js has no banned words or alert() and SQL migration has RLS + security definer", () => {
  const js = fs.readFileSync(path.join(REPO, "parlays.js"), "utf8");
  assert.doesNotMatch(js, /\b(paper|bankroll|stake)\b/i);
  assert.doesNotMatch(js, /\balert\s*\(/);

  const sql = fs.readFileSync(path.join(REPO, "supabase/migrations/20261230_2_parlays.sql"), "utf8");
  assert.match(sql, /enable row level security/i);
  assert.match(sql, /create or replace function public\.post_parlay/i);
  assert.match(sql, /DUPLICATE_GAME/);
  assert.match(sql, /PRICE_CHANGED/);
  assert.match(sql, /perform private\.grade_pending_parlays\(\)/i);
});
