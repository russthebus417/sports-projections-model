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

function pwGame(id, sport, away, home, books, opts = {}) {
  return makeGame(id, sport, away, home, Object.assign({ markets: [{
    market: "total", side_labels: { a: "over", b: "under" },
    model: { prob_a: 0.80, prob_b: 0.20 },   // raw model disagreement must not drive suggestions
    consensus: { line: books[0].a.line, n_books: books.length },
    best: opts.best || [],
    books
  }] }, opts));
}
const bk = (book, line, over, under, stale = false) => ({ book, a: { line, price: over }, b: { line, price: under }, stale });

test("+EV parlay suggestions use better-price plays at one sportsbook and enforce guardrails", () => {
  const { Parlays } = freshEnv();
  // FanDuel pays more on the under than DraftKings/BetMGM say is fair.
  const g1 = pwGame("1", "nba", "BOS", "NYK", [bk("FanDuel", 220.5, -125, 105), bk("DraftKings", 220.5, -110, -110), bk("BetMGM", 220.5, -110, -110)]);
  const g2 = pwGame("2", "nhl", "EDM", "TOR", [bk("FanDuel", 6.5, 105, -125), bk("DraftKings", 6.5, -110, -110), bk("BetMGM", 6.5, -110, -110)]);
  const opts = { nowMs: FIXED_NOW_MS, snapshotAgeMin: 5 };
  const list = Parlays.buildEvParlays([g1, g2], opts);
  assert.equal(list.length, 1);
  assert.equal(list[0].same_book, true);
  assert.equal(list[0].book, "FanDuel");
  assert.equal(list[0].leg_count, 2);
  assert.ok(list[0].ev > 0.02 && list[0].ev < 0.22, "believable EV, got " + list[0].ev);
  list[0].legs.forEach((l) => { assert.ok(l.leg_ev <= 0.05 && l.play_prob > 0.45 && l.play_prob < 0.6); assert.equal(l.book, "FanDuel"); });

  // Exclusions: degraded, suspect, stale books, sports outside price watch, old snapshot, paused kind.
  const bad = [
    pwGame("3", "nba", "MIA", "CHI", [bk("FanDuel", 220.5, -125, 105), bk("DraftKings", 220.5, -110, -110), bk("BetMGM", 220.5, -110, -110)], { dq: "degraded" }),
    pwGame("4", "nba", "LAL", "GSW", [bk("FanDuel", 220.5, -125, 105), bk("DraftKings", 220.5, -110, -110), bk("BetMGM", 220.5, -110, -110)], { suspects: [{ reason: "outlier" }] }),
    pwGame("6", "nba", "PHX", "DEN", [bk("FanDuel", 220.5, -125, 105, true), bk("DraftKings", 220.5, -110, -110, true), bk("BetMGM", 220.5, -110, -110, true)])
  ];
  assert.equal(Parlays.buildEvParlays(bad, opts).length, 0);
  assert.equal(Parlays.buildEvParlays([g1, g2], { nowMs: FIXED_NOW_MS, snapshotAgeMin: 60 }).length, 0);
  assert.equal(Parlays.buildEvParlays([g1, g2], { nowMs: FIXED_NOW_MS }).length, 0, "unknown snapshot age is not suggested");
  assert.equal(Parlays.buildEvParlays([g1, g2], Object.assign({ pausedKinds: { "price:nba": 1 } }, opts)).length, 0);

  // No mixed-book fallback: legs only at different books cannot form a suggestion.
  const g3 = pwGame("7", "nhl", "EDM", "TOR", [bk("BetMGM", 6.5, 105, -125), bk("DraftKings", 6.5, -110, -110), bk("Caesars", 6.5, -110, -110)]);
  assert.equal(Parlays.buildEvParlays([g1, g3], opts).length, 0);

  // best[] line must match the priced line.
  const g4 = pwGame("8", "nhl", "EDM", "TOR", [bk("FanDuel", 6.5, 105, -125), bk("DraftKings", 6.5, -110, -110), bk("BetMGM", 6.5, -110, -110)], { best: [{ side: "over", book: "fanduel", book_display: "FanDuel", line: 7.5, price: 105 }] });
  assert.equal(Parlays.buildEvParlays([g1, g4], opts).length, 0);

  const html = Parlays.renderEvSection([g1, g2], opts);
  assert.match(html, /\+EV Parlays/);
  assert.match(html, /Load into slip/);
  assert.match(html, /Play chance/);
  assert.doesNotMatch(html, /Best available/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);

  const emptyHtml = Parlays.renderEvSection(bad, opts);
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
