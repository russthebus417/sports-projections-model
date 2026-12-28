const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");
const appJs = fs.readFileSync(path.join(root, "app.js"), "utf8");
const communityJs = fs.readFileSync(path.join(root, "community.js"), "utf8");
const migrationSql = fs.readFileSync(path.join(root, "supabase/migrations/20261228_community_picks.sql"), "utf8");

test("Community code is lazy-loaded and cache key is community-1", () => {
  assert.match(indexHtml, /\?v=community-1/);
  assert.match(manifestJson, /\?v=community-1/);
  assert.doesNotMatch(indexHtml, /community\.js/);
  assert.doesNotMatch(indexHtml, /supabase-js/);
  assert.match(appJs, /\.\/community\.js\?v=community-1/);
});

test("community.js pins supabase-js version, uses publishable key only, and avoids forbidden words", () => {
  assert.match(communityJs, /@supabase\/supabase-js@2\.49\.4/);
  assert.match(communityJs, /sb_publishable_/);
  assert.doesNotMatch(communityJs, /service_role/i);
  assert.doesNotMatch(communityJs, /sb_secret_/i);
  assert.doesNotMatch(communityJs, /\b(paper|bankroll|stake)\b/i);
  assert.doesNotMatch(communityJs, /window\.alert|window\.confirm/);
});

test("Results page has Community switch and matchup has Post to community + collapsed fold", () => {
  assert.match(appJs, /data-act="results-tab" data-k="community"/);
  assert.match(appJs, /data-act="comm-open-post"/);
  assert.match(appJs, /Post to community/);
  assert.match(appJs, /<details class="comm-matchup-fold" data-comm-game="/);
  assert.doesNotMatch(appJs, /<details class="comm-matchup-fold" open/);
});

test("community.js formatting and error handling work for all markets including soccer draw", () => {
  const ctx = { window: {}, globalThis: {} };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.runInNewContext(communityJs, ctx);
  const C = ctx.RussdexCommunity;
  assert.ok(C, "RussdexCommunity exported");
  assert.equal(C._fmtLine("moneyline", "BOS", null), "BOS ML");
  assert.equal(C._fmtLine("moneyline", "DRAW", null), "Draw");
  assert.equal(C._fmtLine("spread", "BOS", -3.5), "BOS -3.5");
  assert.equal(C._fmtLine("spread", "NYK", 3.5), "NYK +3.5");
  assert.equal(C._fmtLine("total", "over", 220.5), "Over 220.5");
  assert.equal(C._fmtLine("total", "under", 2.5), "Under 2.5");
  assert.equal(C._fmtPrice(145), "+145");
  assert.equal(C._fmtPrice(-110), "-110");
  assert.equal(C._fmtUnits(2.4), "+2.40u");
  assert.equal(C._fmtUnits(-1), "-1.00u");
  assert.match(C._humanizeError("PRICE_CHANGED|-4.5|-115|DraftKings"), /Line moved to -4\.5 -115 \(DraftKings\)/);
  assert.match(C._humanizeError("GAME_STARTED: Picks lock once a game starts."), /Picks lock once a game starts/);
});

test("SQL migration enforces RLS, immutability, caps, and leaderboard threshold", () => {
  for (const tbl of ["public.profiles", "public.games", "public.quotes", "public.game_results", "public.picks", "public.follows", "public.reports"]) {
    assert.ok(migrationSql.includes("alter table " + tbl + " enable row level security"), "RLS enabled on " + tbl);
  }
  assert.match(migrationSql, /unique \(user_id, game_id, market\)/);
  assert.match(migrationSql, /v_today_count >= 20/);
  assert.match(migrationSql, /having count\(\*\) >= 10/);
  assert.match(migrationSql, /set search_path = ''/);
  assert.match(migrationSql, /cron\.schedule/);
});
