"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
// Fixed at noon ET so the "hours ahead" fixtures stay on today even late at night ET.
const Date = require("./fixed-clock")("2026-12-29T17:00:00Z");
const path = require("node:path");

const root = path.join(__dirname, "..");
const appSource = fs.readFileSync(path.join(root, "app.js"), "utf8");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");

function makeEnv(opts = {}) {
  const storage = Object.create(null);
  const toastEl = { textContent: "", hidden: true, classList: { add() {}, remove() {} } };
  const searchEl = { innerHTML: "", hidden: true };
  const appEl = { innerHTML: "" };
  const updatedEl = { textContent: "" };

  const document = {
    readyState: "complete",
    hidden: false,
    activeElement: null,
    querySelector: (s) => ({ "#app": appEl, "#updated": updatedEl })[s] || null,
    querySelectorAll: () => [],
    getElementById: (id) => ({ shareToast: toastEl, globalSearch: searchEl })[id] || null,
    addEventListener() {},
  };

  const sandbox = {
    document,
    window: { scrollY: 0, pageYOffset: 0, scrollTo() {}, addEventListener() {} },
    location: { origin: "https://russthebus417.github.io", pathname: "/sports-projections-model/", hash: "#slate", replace() {} },
    history: { scrollRestoration: "auto", state: null, pushState() {}, replaceState() {}, back() {} },
    localStorage: {
      getItem: (k) => (k in storage ? storage[k] : null),
      setItem: (k, v) => { storage[k] = String(v); },
      removeItem: (k) => { delete storage[k]; },
    },
    sessionStorage: { getItem: () => null, setItem() {} },
    navigator: opts.navigator || {},
    fetch: async () => ({ ok: false, status: 404, json: async () => ({}) }),
    setInterval() {},
    setTimeout,
    clearTimeout,
    console,
    Date,
    Intl,
    URL,
  };

  const hooked = appSource.replace(
    /\}\)\(\);\s*$/,
    "globalThis.t2 = { state, searchCatalog, renderGlobalSearchHtml, pulseToggle, slateGaps, biggestGapsBlock, applySlateSortFilter, renderSlate, gameDetail, slip, fullGameUrl, shareItem, loadMyPicks, toggleMyPick, gradeUserPick, myPicksSummary, renderMyPicks, renderResults, slateInjuries, injuryBoardBlock, mdDiscrepancies, mdPickAction, handleTogglePickBtn, gamePickBar }; })();"
  );
  vm.runInNewContext(hooked, sandbox);
  return { t2: sandbox.t2, storage, toastEl, searchEl };
}

function futureIso(hoursAhead) {
  return new Date(Date.now() + hoursAhead * 3600 * 1000).toISOString();
}

function sampleData() {
  const nbaBigGap = {
    sport: "nba", event_id: "nba1", status: "pre", data_quality_badge: "good", model_weight: 0.5,
    start_utc: futureIso(4),
    away: { abbr: "CHA", name: "Charlotte Hornets" },
    home: { abbr: "MIA", name: "Miami Heat" },
    proj: { margin_home: -2.0, total: 228.5, away_win_prob: 0.56, home_win_prob: 0.44 },
    markets: [
      { market: "spread", consensus: { line: -5.5, fair_prob_a: 0.5, fair_prob_b: 0.5 }, model: { prob_a: 0.62, prob_b: 0.38 }, books: [{ book: "DraftKings", line: -5.5, price_a: -110, price_b: -110 }] },
      { market: "total", consensus: { line: 224.5, fair_prob_a: 0.5, fair_prob_b: 0.5 }, model: { prob_a: 0.64, prob_b: 0.36 }, books: [{ book: "DraftKings", line: 224.5, price_a: -110, price_b: -110 }] },
      { market: "moneyline", consensus: { fair_prob_a: 0.42, fair_prob_b: 0.58 }, model: { prob_a: 0.56, prob_b: 0.44 }, books: [{ book: "DraftKings", price_a: 130, price_b: -150 }] },
    ],
    drivers: ["CHA PG LaMelo Ball (Out: -4.2pts)"],
    injury_report: [
      { team: "CHA", player: "LaMelo Ball", status: "Out", position: "PG", detail: "Ankle" },
      { team: "CHA", player: "Depth Bench Guy", status: "Injured Reserve", position: "F", detail: "Foot" },
      { team: "MIA", player: "Jimmy Butler", status: "Questionable", position: "SF", detail: "Knee" },
      { team: "MIA", player: "Bam Adebayo", status: "Active", position: "C", detail: "" },
    ],
  };

  const nbaEarlierSmall = {
    sport: "nba", event_id: "nba2", status: "pre", data_quality_badge: "good", model_weight: 0.5,
    start_utc: futureIso(2),
    away: { abbr: "BOS", name: "Boston Celtics" },
    home: { abbr: "NY", name: "New York Knicks" },
    proj: { margin_home: 1.5, total: 221.0, away_win_prob: 0.47, home_win_prob: 0.53 },
    markets: [
      { market: "spread", consensus: { line: -1.5, fair_prob_a: 0.5, fair_prob_b: 0.5 }, model: { prob_a: 0.5, prob_b: 0.5 }, books: [{ book: "FanDuel", line: -1.5, price_a: -110, price_b: -110 }] },
      { market: "total", consensus: { line: 220.5, fair_prob_a: 0.5, fair_prob_b: 0.5 }, model: { prob_a: 0.51, prob_b: 0.49 }, books: [{ book: "FanDuel", line: 220.5, price_a: -110, price_b: -110 }] },
      { market: "moneyline", consensus: { fair_prob_a: 0.47, fair_prob_b: 0.53 }, model: { prob_a: 0.47, prob_b: 0.53 }, books: [{ book: "FanDuel", price_a: 110, price_b: -130 }] },
    ],
    drivers: ["BOS C Kristaps Porzingis (Doubtful: -2.1pts)"],
    injury_report: [
      { team: "BOS", player: "Kristaps Porzingis", status: "Doubtful", position: "C", detail: "Calf" },
    ],
  };

  const finalNba = {
    sport: "nba", event_id: "fin1", status: "final",
    start_utc: futureIso(-20),
    away: { abbr: "LAL", name: "Los Angeles Lakers" },
    home: { abbr: "GS", name: "Golden State Warriors" },
    result: { away_score: 115, home_score: 110 },
    markets: [],
  };

  const finalSoccerDraw = {
    sport: "soccer", event_id: "soc1", status: "final",
    start_utc: futureIso(-18),
    away: { abbr: "ARS", name: "Arsenal" },
    home: { abbr: "CHE", name: "Chelsea" },
    result: { away_score: 1, home_score: 1 },
    markets: [],
  };

  return {
    meta: { generated_at_et: new Date().toISOString(), sports: ["nba", "soccer"] },
    slate: [nbaBigGap, nbaEarlierSmall],
    recent: [finalNba, finalSoccerDraw],
    consolidated_discrepancies: [
      { sport: "nba", event_id: "nba2", market: "total", side: "over", line: 220.5, price: -110, book: "FanDuel", tier: "actionable", dq: "good", p_indep: 0.62, p_informed: 0.6, p_market: 0.5, ev: 0.05, ev_cons: 0.03, stake_fraction: 0.01 },
    ],
    price_watch: { latest: [{ sport: "nba", matchup: "BOS @ NY", start_utc: futureIso(2), market: "total", side: "over", line: 220.5, price: -102, book: "FanDuel", status: "open", ev: 0.04, p_fair: 0.54, p_need: 0.505, flagged_at: new Date().toISOString() }] },
  };
}

test("Every file is asked for with the same version, so a release is never half old", () => {
  const seen = new Set([...(indexHtml + manifestJson).matchAll(/\?v=([a-z0-9-]+)/g)].map((m) => m[1]));
  assert.equal(seen.size, 1, [...seen].join(", "));
  assert.match(indexHtml, /styles\.css\?v=/);
  assert.match(indexHtml, /app\.js\?v=/);
});

test("Item 7: Global search button in header and searches games, teams, and players", () => {
  assert.match(indexHtml, /id="searchBtn"/);
  assert.match(indexHtml, /id="globalSearch"/);

  const { t2 } = makeEnv();
  t2.state.data = sampleData();
  t2.state.teams = {
    sports: {
      nba: { teams: [{ abbr: "CHA", short: "Hornets", name: "Charlotte Hornets", record: "15-14" }] },
      ufc: { teams: [{ abbr: "PEREIRA", short: "Pereira", name: "Alex Pereira", record: "12-2" }] },
    },
  };
  t2.state.props = {
    games: {
      "nba:nba1": { "Brandon Miller": { team: "CHA", stats: { pts: { line: 20.5 } } } },
    },
  };

  const r1 = t2.searchCatalog("hornets");
  assert.equal(r1.games.length, 1);
  assert.equal(r1.games[0].event_id, "nba1");
  assert.equal(r1.teams.length, 1);
  assert.equal(r1.teams[0].abbr, "CHA");

  const r2 = t2.searchCatalog("brandon miller");
  assert.equal(r2.players.length, 1);
  assert.equal(r2.players[0].name, "Brandon Miller");

  const r3 = t2.searchCatalog("lamelo");
  assert.equal(r3.players.length, 1);
  assert.equal(r3.players[0].name, "LaMelo Ball");

  const html = t2.renderGlobalSearchHtml("hornets");
  assert.match(html, /data-act="gsearch-game"/);
  assert.match(html, /data-act="gsearch-team"/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake)\b/i);
});

test("Item 8: Slate-wide Biggest Russdex gaps tab reuses mdDiscrepancies and s1-s5 tiers labeled as Russdex leans", () => {
  const { t2 } = makeEnv();
  t2.state.data = sampleData();

  const toggleHtml = t2.pulseToggle();
  assert.match(toggleHtml, /data-k="gaps"[^>]*>Biggest gaps/);
  assert.match(toggleHtml, /data-k="injuries"[^>]*>Injuries/);

  const gaps = t2.slateGaps("all");
  assert.ok(gaps.length >= 2, "Should find multiple gaps on nba1");
  assert.equal(gaps[0].g.event_id, "nba1");

  const html = t2.biggestGapsBlock();
  assert.match(html, /Biggest Russdex gaps/);
  assert.match(html, /Russdex lean/);
  assert.match(html, /class="md-card md-t[1-5]"/);
  assert.match(html, /class="md-key"/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake|model)\b/i);
});

test("Item 9: Sort and filter Today games list by start time, number of plays, and biggest gap", () => {
  const { t2 } = makeEnv();
  t2.state.data = sampleData();

  // Default sort: start time (nba2 is 2h ahead, nba1 is 4h ahead)
  let groups = [["Upcoming", t2.state.data.slate.slice()], ["Live", []], ["Final", []]];
  t2.state.slateSort = "time";
  t2.state.slateFilter = "all";
  let out = t2.applySlateSortFilter(groups);
  assert.deepEqual(out[0][1].map((g) => g.event_id), ["nba2", "nba1"]);

  // Sort by biggest gap: nba1 has big gaps, nba2 has none
  t2.state.slateSort = "gap";
  out = t2.applySlateSortFilter(groups);
  assert.deepEqual(out[0][1].map((g) => g.event_id), ["nba1", "nba2"]);

  // Sort by most plays: nba2 has an actionable pick signal
  t2.state.slateSort = "plays";
  out = t2.applySlateSortFilter(groups);
  assert.deepEqual(out[0][1].map((g) => g.event_id), ["nba2", "nba1"]);

  // Filter: Has plays
  t2.state.slateFilter = "plays";
  out = t2.applySlateSortFilter(groups);
  assert.deepEqual(out[0][1].map((g) => g.event_id), ["nba2"]);

  // Filter: Big gaps
  t2.state.slateFilter = "gaps";
  out = t2.applySlateSortFilter(groups);
  assert.deepEqual(out[0][1].map((g) => g.event_id), ["nba1"]);

  // Rendered Today view has controls
  t2.state.slateFilter = "all";
  t2.state.slateSort = "time";
  const slateHtml = t2.renderSlate();
  assert.match(slateHtml, /class="slate-controls"/);
  assert.match(slateHtml, /data-act="slate-sort"/);
  assert.match(slateHtml, /data-act="slate-filter"/);
});

test("Item 12: Share button on matchups and plays uses #game/<id> URLs with native share and clipboard fallback", async () => {
  let sharedPayload = null;
  const envNative = makeEnv({
    navigator: {
      share: async (p) => { sharedPayload = p; },
    },
  });
  envNative.t2.state.data = sampleData();
  const g = envNative.t2.state.data.slate[0];

  const detailHtml = envNative.t2.gameDetail(g, false, false);
  assert.match(detailHtml, /data-act="share-game"/);
  assert.match(detailHtml, /data-id="nba:nba1"/);

  const slipHtml = envNative.t2.slip({
    id: "p1", g, kind: "early", market: "total", side: "over", line: 224.5,
    title: "CHA @ MIA", pick: "Over 224.5", price: -110, floor: -120, book: "DraftKings",
    us: 0.58, need: 0.52,
  }, "slate");
  assert.match(slipHtml, /data-act="share-play"/);
  assert.match(slipHtml, /data-id="nba:nba1"/);

  const url = envNative.t2.fullGameUrl("nba:nba1");
  assert.equal(url, "https://russthebus417.github.io/sports-projections-model/#game/nba%3Anba1");

  const rNative = await envNative.t2.shareItem({ id: "nba:nba1", title: "CHA @ MIA", text: "Check matchup", url });
  assert.equal(rNative.method, "native");
  assert.equal(sharedPayload.url, url);

  // Clipboard fallback when navigator.share is absent
  let copiedText = null;
  const envClip = makeEnv({
    navigator: {
      clipboard: { writeText: async (txt) => { copiedText = txt; } },
    },
  });
  const rClip = await envClip.t2.shareItem({ id: "nba:nba1", title: "CHA @ MIA", text: "Check matchup", url });
  assert.equal(rClip.method, "clipboard");
  assert.equal(copiedText, url);
  assert.equal(envClip.toastEl.textContent, "Link copied");
});

test("Item 13: My Picks persists in localStorage, grades from published results, and avoids money wording", () => {
  const { t2, storage } = makeEnv();
  t2.state.data = sampleData();

  // Save 4 picks on finished games + 1 pending
  // LAL 115 - GS 110 (total = 225, LAL won by 5)
  t2.toggleMyPick({ gameId: "nba:fin1", sport: "nba", away: "LAL", home: "GS", matchup: "LAL @ GS", market: "spread", side: "LAL", line: -3.5, label: "LAL -3.5" }); // Won (115 - 3.5 > 110)
  t2.toggleMyPick({ gameId: "nba:fin1", sport: "nba", away: "LAL", home: "GS", matchup: "LAL @ GS", market: "total", side: "under", line: 220.5, label: "Under 220.5" }); // Lost (225 > 220.5)
  t2.toggleMyPick({ gameId: "nba:fin1", sport: "nba", away: "LAL", home: "GS", matchup: "LAL @ GS", market: "total", side: "over", line: 225, label: "Over 225" }); // Push (225 === 225)
  t2.toggleMyPick({ gameId: "soccer:soc1", sport: "soccer", away: "ARS", home: "CHE", matchup: "ARS @ CHE", market: "moneyline", side: "DRAW", line: null, label: "Draw" }); // Won (1-1)
  t2.toggleMyPick({ gameId: "nba:nba1", sport: "nba", away: "CHA", home: "MIA", matchup: "CHA @ MIA", market: "moneyline", side: "CHA", line: null, label: "CHA ML" }); // Pending

  assert.ok(storage.russdex_my_picks_v1, "Persisted to localStorage");
  t2.state.myPicks = [];
  t2.loadMyPicks();
  assert.equal(t2.state.myPicks.length, 5);

  const sum = t2.myPicksSummary(t2.state.myPicks);
  assert.equal(sum.won, 2);
  assert.equal(sum.lost, 1);
  assert.equal(sum.push, 1);
  assert.equal(sum.pending, 1);
  assert.ok(Math.abs(sum.hitRate - 2 / 3) < 1e-6);

  t2.state.resultsTab = "picks";
  const html = t2.renderResults();
  assert.match(html, /My Picks \(5\)/);
  assert.match(html, /2-1-1/);
  assert.match(html, /Won/);
  assert.match(html, /Lost/);
  assert.match(html, /Push/);
  assert.match(html, /Pending/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake|wager|units|profit|payout|Log a bet|My bets)\b|\$/i);
});

test("Item 14: Injury board lists key absences across today's games with filters", () => {
  const { t2 } = makeEnv();
  t2.state.data = sampleData();

  const keyGroups = t2.slateInjuries("key");
  assert.equal(keyGroups.length, 2);
  const keyNames = keyGroups.flatMap((x) => x.rows.map((r) => r.player));
  assert.ok(keyNames.includes("LaMelo Ball"));
  assert.ok(keyNames.includes("Kristaps Porzingis"));
  assert.ok(!keyNames.includes("Jimmy Butler"), "Questionable excluded from key absences");
  assert.ok(!keyNames.includes("Bam Adebayo"), "Active excluded from key absences");

  const qGroups = t2.slateInjuries("questionable");
  const qNames = qGroups.flatMap((x) => x.rows.map((r) => r.player));
  assert.ok(qNames.includes("Jimmy Butler"));

  const html = t2.injuryBoardBlock();
  assert.match(html, /Injury board/);
  assert.match(html, /LaMelo Ball/);
  assert.match(html, /Kristaps Porzingis/);
  assert.doesNotMatch(html, /Bam Adebayo/);
  assert.doesNotMatch(html, /\b(paper|bankroll|stake|model)\b/i);
});

test("Part A.2: Injury board Key absences excludes low-impact depth IR players while All listed keeps them", () => {
  const { t2 } = makeEnv();
  t2.state.data = sampleData();

  const keyNames = t2.slateInjuries("key").flatMap((x) => x.rows.map((r) => r.player));
  assert.ok(keyNames.includes("LaMelo Ball"), "High-impact driver player included in Key absences");
  assert.ok(!keyNames.includes("Depth Bench Guy"), "Low-impact IR player excluded from Key absences");

  const allNames = t2.slateInjuries("all").flatMap((x) => x.rows.map((r) => r.player));
  assert.ok(allNames.includes("Depth Bench Guy"), "Low-impact IR player kept under All listed");

  const html = t2.injuryBoardBlock();
  assert.match(html, /~4\.2 pts/, "Displays driver impact estimate");
});

test("Part A.3: Play card Share uses compact corner icon instead of a full bottom bar", () => {
  const { t2 } = makeEnv();
  t2.state.data = sampleData();
  const g = t2.state.data.slate[0];
  const slipHtml = t2.slip({
    id: "p1", g, kind: "nhl", market: "prop", side: "under", line: 1.5,
    title: "Jamie Benn", pick: "Under 1.5 shots on goal", price: 140, floor: 125, book: "Caesars",
    us: 0.46, need: 0.42, m: { line: 1.5, l10: [1, 2, 0] },
  }, "slate");
  assert.match(slipHtml, /class="slip-corner-acts"/);
  assert.match(slipHtml, /class="slip-icon-btn"[^>]*data-act="share-play"/);
  assert.doesNotMatch(slipHtml, /class="slip-bar"/);
});

test("Part A.4: Saving a pick from a Russdex lean card stores that card's side (Dolphins +4.5 -> MIA +4.5)", () => {
  const { t2 } = makeEnv();
  const lacMia = {
    sport: "nfl", event_id: "nfl_lac_mia", status: "pre", data_quality_badge: "good", model_weight: 0,
    start_utc: futureIso(3),
    away: { abbr: "LAC", name: "Los Angeles Chargers" },
    home: { abbr: "MIA", name: "Miami Dolphins" },
    proj: { margin_home: -0.07, total: 42.75, home_win_prob: 0.4972, away_win_prob: 0.5028 },
    markets: [
      { market: "spread", consensus: { line: 4.5, fair_prob_a: 0.4908, fair_prob_b: 0.5092 }, model: { prob_a: 0.4, prob_b: 0.6 }, books: [{ book: "BetMGM", a: { line: -4.5, price: -102 }, b: { line: 4.5, price: -108 } }] },
    ],
  };
  t2.state.data = { meta: { generated_at_et: new Date().toISOString(), sports: ["nfl"] }, slate: [lacMia], recent: [] };
  const rows = t2.mdDiscrepancies(lacMia);
  const spreadRow = rows.find((r) => r.market === "spread");
  assert.ok(spreadRow, "Spread discrepancy exists");
  assert.equal(spreadRow.side, "MIA");
  assert.equal(spreadRow.line, 4.5);
  assert.match(spreadRow.title, /Dolphins \+4\.5/);

  const actionHtml = t2.mdPickAction(lacMia, spreadRow, false);
  assert.match(actionHtml, /data-side="MIA"/);
  assert.match(actionHtml, /data-line="4\.5"/);
  assert.match(actionHtml, /data-label="Dolphins \+4\.5"/);

  // Simulate clicking that exact button
  const attrs = {};
  actionHtml.replace(/data-([a-z-]+)="([^"]*)"/g, (_, k, v) => { attrs["data-" + k] = v; });
  t2.handleTogglePickBtn({ getAttribute: (k) => (k in attrs ? attrs[k] : null) });

  assert.equal(t2.state.myPicks.length, 1);
  assert.equal(t2.state.myPicks[0].side, "MIA");
  assert.equal(t2.state.myPicks[0].line, 4.5);
  assert.equal(t2.state.myPicks[0].label, "Dolphins +4.5");

  // Grade when LAC wins 24-21 (MIA +4.5 covers!)
  lacMia.status = "final";
  lacMia.result = { away_score: 24, home_score: 21 };
  const gr = t2.gradeUserPick(t2.state.myPicks[0]);
  assert.equal(gr.status, "won");
});
