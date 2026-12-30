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

test("parlay slip allows same-game legs, enforces 8-leg cap, and persists", () => {
  const { Parlays, store } = freshEnv();
  Parlays.clearSlip();

  Parlays.addLeg({ game_id: "nba:1", sport: "nba", away_abbr: "BOS", home_abbr: "NYK", market: "moneyline", side: "BOS", price: -120, book: "FanDuel" });
  Parlays.addLeg({ game_id: "nba:1", sport: "nba", away_abbr: "BOS", home_abbr: "NYK", market: "total", side: "over", line: 220.5, price: -110, book: "FanDuel" });
  assert.equal(Parlays.getSlip().legs.length, 2, "compatible legs from the same game can be combined");
  assert.equal(Parlays.getSlip().legs[0].market, "moneyline");

  for (let i = 3; i <= 8; i++) {
    const r = Parlays.addLeg({ game_id: "nba:" + i, sport: "nba", away_abbr: "A" + i, home_abbr: "H" + i, market: "moneyline", side: "A" + i, price: 110, book: "FanDuel" });
    assert.equal(r.ok, true);
  }
  assert.equal(Parlays.getSlip().legs.length, 8);
  const ninth = Parlays.addLeg({ game_id: "nba:9", sport: "nba", away_abbr: "A9", home_abbr: "H9", market: "moneyline", side: "A9", price: 110, book: "FanDuel" });
  assert.equal(ninth.ok, false);
  assert.equal(Parlays.getSlip().legs.length, 8);

  assert.ok(store.get("dsc_parlay_slip_v1"), "slip should persist to localStorage");
  Parlays.removeLeg("nba:1", 0);
  assert.equal(Parlays.getSlip().legs.length, 7);
assert.equal(Parlays.getSlip().legs[0].market, "total");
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
  assert.match(html, /Fair chance/);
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


// ---- Parlays v2: Player props, untested sports, and generated names ----

test("generateParlayName is deterministic, sport-aware, and free of banned words", () => {
  const { Parlays: P } = freshEnv();
  const propLegs = [
    { game_id: "nba:1", sport: "nba", market: "prop", player_name: "Ausar Thompson", player_team: "DET", stat_key: "reb", side: "under", line: 8.5, price: -113 },
    { game_id: "nba:2", sport: "nba", market: "prop", player_name: "OG Anunoby", player_team: "NYK", stat_key: "reb", side: "under", line: 5.5, price: -127 }
  ];
  const n1 = P.generateParlayName(propLegs);
  const n2 = P.generateParlayName([propLegs[1], propLegs[0]]);
  assert.ok(n1.length >= 6 && n1.length <= 48, "name length reasonable: " + n1);
  assert.equal(n1, n2, "same legs in different order must produce the exact same name");
  assert.equal(n1, "Anno-No-Boards");

  // Sport-scoped nicknames: NHL WSH/TOR must NOT be Wizards/Raptors
  const nhlLegs = [
    { game_id: "nhl:1", sport: "nhl", market: "total", side: "under", line: 6, away_abbr: "WSH", home_abbr: "NYI", away_name: "Washington Capitals", home_name: "New York Islanders" },
    { game_id: "nhl:2", sport: "nhl", market: "total", side: "over", line: 6, away_abbr: "TOR", home_abbr: "LA", away_name: "Toronto Maple Leafs", home_name: "Los Angeles Kings" }
  ];
  const nhlName = P.generateParlayName(nhlLegs);
  assert.ok(!/Wizards|Raptors/i.test(nhlName), "NHL name must not use NBA nicknames: " + nhlName);
  assert.ok(/Caps|Leafs/i.test(nhlName), "NHL name should use NHL nicknames: " + nhlName);

  // Check banned words across several leg combos
  const samples = [
    n1, nhlName,
    P.generateParlayName([propLegs[0], nhlLegs[0]]),
    P.generateParlayName([
      { game_id: "soccer:1", sport: "soccer", market: "moneyline", side: "LIV", away_abbr: "COV", home_abbr: "LIV", away_name: "Coventry City", home_name: "Liverpool" },
      { game_id: "soccer:2", sport: "soccer", market: "moneyline", side: "RMA", away_abbr: "GET", home_abbr: "RMA", away_name: "Getafe", home_name: "Real Madrid" }
    ])
  ];
  for (const name of samples) {
    assert.ok(!/\b(paper|bankroll|stake)\b/i.test(name), "banned word in name: " + name);
  }
});

test("propEvLegs and buildEvParlays include tested props, mix with game legs, and enforce one leg per game", () => {
  const { Parlays: P } = freshEnv();
  const nowMs = Date.parse("2026-12-30T15:00:00Z");
  const games = [
    {
      sport: "nba", event_id: "p1", status: "STATUS_SCHEDULED", start_utc: "2026-12-31T00:00:00Z",
      away: { abbr: "DET", name: "Detroit Pistons" }, home: { abbr: "NO", name: "New Orleans Pelicans" },
      markets: []
    },
    {
      sport: "nba", event_id: "p2", status: "STATUS_SCHEDULED", start_utc: "2026-12-31T01:00:00Z",
      away: { abbr: "NYK", name: "New York Knicks" }, home: { abbr: "UTA", name: "Utah Jazz" },
      markets: []
    }
  ];
  const props = {
    generated_at: "2026-12-30T14:55:00Z",
    games: {
      "nba:p1": {
        "Ausar Thompson": {
          team: "DET", sit: 0.05,
          stats: {
            reb: {
              line: 8.5,
              books: [
                { book: "BetRivers", line: 8.5, over: -108, under: -113 },
                { book: "DraftKings", line: 8.5, over: 108, under: -135 },
                { book: "FanDuel", line: 8.5, over: 106, under: -132 },
                { book: "BetMGM", line: 8.5, over: 105, under: -130 }
              ]
            }
          }
        }
      },
      "nba:p2": {
        "OG Anunoby": {
          team: "NYK", sit: 0.05,
          stats: {
            reb: {
              line: 5.5,
              books: [
                { book: "BetRivers", line: 5.5, over: -105, under: -127 },
                { book: "DraftKings", line: 5.5, over: -110, under: -115 }
              ]
            }
          }
        }
      }
    },
    top: {
      "nba:p2": [
        { player: "OG Anunoby", team: "NYK", stat: "reb", side: "under", line: 5.5, price: -127, book: "BetRivers", market: 0.54, ours: 0.61, proj: 4.8, gap: 0.07 }
      ]
    }
  };

  const combos = P.buildEvParlays(games, { nowMs, snapshotAgeMin: 5, props, propsAgeMin: 5, includeUntested: false });
  assert.equal(combos.length, 1);
  assert.equal(combos[0].book, "BetRivers");
  assert.equal(combos[0].untested, false);
  assert.ok(combos[0].name && combos[0].name.length > 0);
  assert.equal(combos[0].legs[0].market, "prop");
  assert.equal(P.fmtLegPick(combos[0].legs[0]), "Under 8.5 Reb");

  // Stale props must produce zero prop legs
  const stale = P.propEvLegs(games, { nowMs, snapshotAgeMin: 5, props, propsAgeMin: 90 });
  assert.equal(stale.length, 0);
});

test("untested sports toggle includes soccer 3-way ML with true 3-way devig and marks combos Untested", () => {
  const { Parlays: P } = freshEnv();
  const nowMs = Date.parse("2026-12-30T15:00:00Z");
  const soccerGames = [
    {
      sport: "soccer", event_id: "s1", status: "Scheduled", start_utc: "2027-01-03T12:00:00Z",
      away: { abbr: "COV", name: "Coventry City" }, home: { abbr: "LIV", name: "Liverpool" },
      markets: [{
        market: "moneyline", three_way: true, side_labels: { a: "COV", d: "DRAW", b: "LIV" },
        books: [
          { book: "Caesars", a: { price: 360 }, d: { price: 340 }, b: { price: -155 } },
          { book: "DraftKings", a: { price: 390 }, d: { price: 360 }, b: { price: -190 } },
          { book: "FanDuel", a: { price: 400 }, d: { price: 355 }, b: { price: -188 } },
          { book: "BetMGM", a: { price: 385 }, d: { price: 350 }, b: { price: -185 } }
        ]
      }]
    },
    {
      sport: "soccer", event_id: "s2", status: "Scheduled", start_utc: "2027-01-03T15:00:00Z",
      away: { abbr: "GET", name: "Getafe" }, home: { abbr: "RMA", name: "Real Madrid" },
      markets: [{
        market: "moneyline", three_way: true, side_labels: { a: "GET", d: "DRAW", b: "RMA" },
        books: [
          { book: "Caesars", a: { price: 340 }, d: { price: 330 }, b: { price: -145 } },
          { book: "DraftKings", a: { price: 370 }, d: { price: 345 }, b: { price: -175 } },
          { book: "FanDuel", a: { price: 375 }, d: { price: 340 }, b: { price: -172 } },
          { book: "BetMGM", a: { price: 365 }, d: { price: 340 }, b: { price: -170 } }
        ]
      }]
    },
    {
      // Incomplete 3-way row (missing draw) must be skipped
      sport: "soccer", event_id: "s3", status: "Scheduled", start_utc: "2027-01-03T18:00:00Z",
      away: { abbr: "AAA", name: "Club A" }, home: { abbr: "BBB", name: "Club B" },
      markets: [{
        market: "moneyline", three_way: true, side_labels: { a: "AAA", d: "DRAW", b: "BBB" },
        books: [
          { book: "Caesars", a: { price: 200 }, b: { price: -150 } },
          { book: "DraftKings", a: { price: 220 }, b: { price: -260 } },
          { book: "FanDuel", a: { price: 220 }, b: { price: -260 } },
          { book: "BetMGM", a: { price: 220 }, b: { price: -260 } }
        ]
      }]
    }
  ];

  // Off by default: 0 tested parlays
  const def = P.buildEvParlays(soccerGames, { nowMs, snapshotAgeMin: 5, includeUntested: false });
  assert.equal(def.length, 0);

  // Empty tested view should offer one-tap Show untested button
  const emptyHtml = P.renderEvSection(soccerGames, { nowMs, snapshotAgeMin: 5, includeUntested: false });
  assert.ok(emptyHtml.includes("Show untested"), "empty state should link to Show untested when untested parlays exist");

  // Enabled: finds soccer combo, skips incomplete s3, marks untested: true
  const on = P.buildEvParlays(soccerGames, { nowMs, snapshotAgeMin: 5, includeUntested: true });
  assert.equal(on.length, 1);
  assert.equal(on[0].untested, true);
  assert.ok(on[0].legs.every((l) => l.game_id !== "soccer:s3"), "incomplete 3-way row must be skipped");

  const onHtml = P.renderEvSection(soccerGames, { nowMs, snapshotAgeMin: 5, includeUntested: true });
  assert.ok(onHtml.includes("Untested"), "untested suggestion must render Untested badge");
});

test("v2 migration defines prop quotes/results, additive sync, and revokes anon/public execute", () => {
  const sql = fs.readFileSync(path.join(REPO, "supabase/migrations/20261230_5_parlay_props_names.sql"), "utf8");
  assert.ok(sql.includes("private.prop_quotes"));
  assert.ok(sql.includes("private.prop_results"));
  assert.ok(sql.includes("private.store_prop_quotes"));
  assert.ok(sql.includes("private.store_prop_results"));
  assert.ok(sql.includes("store_market_refs") && sql.includes("store_book_quotes") && sql.includes("update_contests"), "sync must stay additive");
  assert.ok(sql.includes("p_name text default null"), "post_parlay must remain backward-compatible with 3-arg callers");
  assert.ok(sql.includes("revoke all on function public.post_parlay(jsonb, numeric, text, text) from public, anon"));
});

test("cleanup: suggestions prefer near games, show later dates, and collapse untested results", () => {
  const { Parlays: P } = freshEnv();
  const books = () => [bk("FanDuel", 220.5, -125, 105), bk("DraftKings", 220.5, -110, -110), bk("BetMGM", 220.5, -110, -110)];
  const game = (id, hours) => pwGame(String(id), "nba", "BOS", "NYK", books(), { startMs: FIXED_NOW_MS + hours * 3600000 });
  const opts = { nowMs: FIXED_NOW_MS, snapshotAgeMin: 5 };
  const near = [1, 2, 3, 4, 5, 6].map(i => game(i, 3));
  const later = [7, 8].map(i => game(i, 60));
  const list = P.buildEvParlays(near.concat(later), Object.assign({ includeUntested: true }, opts));
  assert.equal(list.length, 3);
  assert.ok(list.every(c => c.combined_price >= 100));
  assert.ok(list.every(c => c.legs.every(l => l.game_id !== "nba:7" && l.game_id !== "nba:8")));
  const html = P.renderEvSection(near.concat(later), Object.assign({ includeUntested: true }, opts));
  assert.equal((html.match(/ev-parlay-card ev-extra/g) || []).length, 1);
  assert.match(html, /See 1 more/);

  const fallback = P.renderEvSection(later, opts);
  assert.match(fallback, /ev-parlay-date/);
  assert.equal(P.buildEvParlays(later, Object.assign({ strictWindow: true }, opts)).length, 0);
  assert.equal(P.buildEvParlays([game(9, 200), game(10, 201)], opts).length, 0);

  const favorites = [1, 2].map(id => makeGame("f" + id, "nba", "BOS", "NYK", { markets: [{
    market: "moneyline", side_labels: { a: "BOS", b: "NYK" },
    books: [
      { book: "FanDuel", a: { price: -330 }, b: { price: 280 } },
      { book: "DraftKings", a: { price: -400 }, b: { price: 320 } },
      { book: "BetMGM", a: { price: -400 }, b: { price: 320 } }
    ]
  }] }));
  assert.equal(P.buildEvParlays(favorites, opts).length, 0);

  const g = near[0];
  P.rememberPublishedGame(g);
  g.markets[0].books[0].b.price = 150;
  g.pricedAt = FIXED_NOW_MS;
  P.rememberPublishedGame(g);
  assert.equal(P.publishedGame(g).markets[0].books[0].b.price, 105);
  assert.equal(P.publishedGame(g).pricedAt, undefined);
  const props = { generated_at: new Date(FIXED_NOW_MS).toISOString(), games: { "nba:1": { Player: { stats: { pts: { line: 10, books: [] } } } } }, top: {} };
  P.rememberPublishedProps(props);
  props.games["nba:1"].Player.stats.pts.line = 11;
  assert.equal(P.publishedProps(props).games["nba:1"].Player.stats.pts.line, 10);
});

test("cleanup: directional names use short clubs and adding a player keeps the slip closed", () => {
  const { Parlays: P } = freshEnv();
  const leg = { game_id: "soccer:1", sport: "soccer", market: "moneyline", side: "INT", away_abbr: "ROM", home_abbr: "INT", away_name: "AS Roma", home_name: "Internazionale", price: -120, book: "FanDuel" };
  const other = { game_id: "soccer:2", sport: "soccer", market: "moneyline", side: "RMA", away_abbr: "GET", home_abbr: "RMA", away_name: "Getafe", home_name: "Real Madrid", price: 110, book: "FanDuel" };
  const name = P.generateParlayName([leg, other]);
  assert.equal(name, "The Royal Madrid Court");
  assert.doesNotMatch(name, /Internazionale|Real Madrid/);

  const under = i => ({ game_id: "nba:u" + i, sport: "nba", market: "prop", player_name: "Player " + i, stat_key: "pts", side: "under", line: 20.5, price: 100, book: "FanDuel" });
  for (let i = 0; i < 12; i++) {
    const n = P.generateParlayName([under(i), under(i + 20)]);
    assert.doesNotMatch(n, /Bucket Brigade|Point Storm|Rain of Points|Rim Rockets/);
  }

  P.clearSlip();
  const prop = Object.assign(under(1), { player_name: "Ausar Thompson", away_abbr: "NOP", home_abbr: "DET", team: "DET" });
  assert.equal(P.addLeg(prop, { open: false }).ok, true);
  assert.equal(P.getSlip().open, false);
  assert.equal(P.getSlip().legs[0].player_name, "Ausar Thompson");
});

test("parlay names use one directional pun or a simple fallback", () => {
  const { Parlays: P } = freshEnv();
  const prop = (player_name, stat_key, side, id = "1") => ({
    game_id: "nba:" + id, sport: "nba", market: "prop", player_name, stat_key, side,
    start_utc: "2026-12-31T00:00:00Z"
  });
  const unknown = prop("Jalen Duren", "reb", "over", "9");
  assert.equal(P.generateParlayName([prop("Jeremiah Fears", "ast", "under"), unknown]), "Don't Fear the Dimes");
  assert.equal(P.generateParlayName([prop("OG Anunoby", "reb", "under"), unknown]), "Anno-No-Boards");
  assert.equal(P.generateParlayName([prop("Devin Booker", "pts", "over"), unknown]), "Booker's Latest Bestseller");
  assert.equal(P.generateParlayName([prop("Devin Booker", "pts", "under"), unknown]), "Booker's Closed Chapter");

  const other = prop("Duncan Robinson", "fg3m", "under", "10");
  assert.equal(P.generateParlayName([unknown, other]), "NBA Props Duo");
  const hockey = Object.assign({}, other, { sport: "nhl", market: "total", away_abbr: "VAN", away_name: "Vancouver Canucks" });
  const hockey2 = Object.assign({}, hockey, { game_id: "nhl:11", away_abbr: "MTL", away_name: "Montreal Canadiens" });
  assert.equal(P.generateParlayName([hockey, hockey2]), "NHL Totals Duo");
  const third = Object.assign({}, other, { game_id: "nhl:12", sport: "nhl", player_name: "Pavel Zacha" });
  assert.equal(P.generateParlayName([unknown, other, third]), "Three-Leg Prop Mix");
  assert.equal(P.generateParlayName([unknown, hockey2]), "Wednesday Night Double");
  assert.equal(P.generateParlayName([]), "");

  const players = ["Devin Booker", "Jeremiah Fears", "OG Anunoby", "Connor McDavid", "Patrick Mahomes", "Aaron Judge", "Trevor Moore", "Jalen Duren"];
  for (const player of players) for (const stat of ["pts", "reb", "ast", "sog", "hpts"]) for (const side of ["over", "under"]) {
    const name = P.generateParlayName([prop(player, stat, side), unknown]);
    assert.ok(name.length > 0 && name.length <= 48, name);
    assert.ok(name.split(/\s+/).length <= 5, name);
    assert.doesNotMatch(name, /\+|&\s*Co\.|\b(paper|bankroll|stake)\b/i);
  }
});

test("enabling untested sports shows one untested suggestion before See more", () => {
  const { Parlays: P } = freshEnv();
  const books = () => [bk("FanDuel", 220.5, -125, 105), bk("DraftKings", 220.5, -110, -110), bk("BetMGM", 220.5, -110, -110)];
  const tested = Array.from({ length: 16 }, (_, i) => pwGame("t" + i, "nba", "BOS", "NYK", books()));
  const opts = { nowMs: FIXED_NOW_MS, snapshotAgeMin: 5 };
  for (const hours of [3, 60]) {
    const untested = [1, 2].map(i => pwGame("u" + i, "ncaab", "DUKE", "UNC", books(), { startMs: FIXED_NOW_MS + hours * 3600000 }));
    const games = tested.concat(untested);
    const off = P.buildEvParlays(games, Object.assign({ includeUntested: false }, opts));
    assert.ok(off.every(c => !c.untested));
    const on = P.buildEvParlays(games, Object.assign({ includeUntested: true }, opts));
    assert.equal(on.length, off.length);
    assert.equal(on[0].untested, false);
    assert.equal(on[1].untested, true);
    const html = P.renderEvSection(games, Object.assign({ includeUntested: true }, opts));
    const visible = html.split("<article").slice(1).filter(card => !card.slice(0, card.indexOf(">")).includes("ev-extra"));
    assert.equal(visible.length, 2);
    assert.match(visible[1], /Untested/);
    const ids = on.flatMap(c => c.legs.map(l => l.game_id));
    assert.equal(new Set(ids).size, ids.length);
  }
});

test("+EV Parlays shows Powered by Russdex branding in populated and empty states", () => {
  const { Parlays: P } = freshEnv();
  const books = () => [bk("FanDuel", 220.5, -125, 105), bk("DraftKings", 220.5, -110, -110), bk("BetMGM", 220.5, -110, -110)];
  const games = [
    pwGame("b1", "nba", "BOS", "NYK", books()),
    pwGame("b2", "nhl", "EDM", "TOR", books()),
    pwGame("b3", "ncaab", "DUKE", "UNC", books())
  ];
  const opts = { nowMs: FIXED_NOW_MS, snapshotAgeMin: 5 };
  const populated = P.renderEvSection(games, Object.assign({ includeUntested: true }, opts));
  const empty = P.renderEvSection([], opts);
  const cards = populated.split("<article").slice(1);
  assert.ok(cards.length >= 1);
  const branding = /<span class="ev-parlays-powered"><span class="ev-powered-lbl">Powered by<\/span><img class="ev-powered-mark" src="\.\/russdex-mark\.png"[^>]*><span class="ev-powered-word">Russdex<\/span><\/span>/;
  for (const card of cards) {
    assert.equal((card.match(/class="ev-parlays-powered"/g) || []).length, 1);
    assert.match(card, branding);
  }
  assert.match(empty, /class="ev-parlays-empty[^"]*"><div class="ev-parlays-empty-brand">/);
  assert.match(empty, branding);
  assert.equal((empty.match(/class="ev-parlays-powered"/g) || []).length, 1);

  const before = global.document;
  try {
    global.document = { querySelector: () => ({ getAttribute: () => "./parlays.js?v=rTEST123" }) };
    assert.match(P.renderEvSection([], opts), /src="\.\/russdex-mark\.png\?v=rTEST123"/);
    assert.match(P.renderEvSection(games, opts), /src="\.\/russdex-mark\.png\?v=rTEST123"/);
  } finally {
    if (before === undefined) delete global.document;
    else global.document = before;
  }
  assert.ok(fs.existsSync(path.join(REPO, "russdex-mark.png")));
});
